import fcntl
import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from netmiko import ConnectHandler
from netmiko.exceptions import NetmikoAuthenticationException, NetmikoTimeoutException

from src.alerts import notify_event
from src.config import BACKUPS_DIR, SwitchConfig
from src.tftp_client import TftpUploadError, upload_file_tftp
from src.validators import (
    check_compliance,
    check_interface_vlan_in_config,
    check_vlan_table_completeness,
    find_interfaces_with_access_vlan,
    has_cli_error,
    parse_hostname,
    parse_ip_int_brief,
    parse_vlan_brief,
    parse_vlan_id_not_found,
    short_interface_name,
    validate_hostname,
    validate_vlan_id,
    validate_vlan_name,
)

BACKUPS_DIR.mkdir(parents=True, exist_ok=True)

_DEVICE_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _get_device_lock(target: str) -> threading.Lock:
    with _LOCKS_GUARD:
        if target not in _DEVICE_LOCKS:
            _DEVICE_LOCKS[target] = threading.Lock()
        return _DEVICE_LOCKS[target]


def _atomic_write_text(dest: Path, content: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, dest)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


class SwitchAutomationError(Exception):
    def __init__(
        self,
        message: str,
        stage: str = "general",
        correlation_id: str = "",
        stages: dict | None = None,
    ):
        super().__init__(message)
        self.stage = stage
        self.correlation_id = correlation_id
        self.stages = stages or {}


class CiscoSwitchClient:
    def __init__(self, config: SwitchConfig):
        self.config = config

    @property
    def target_label(self) -> str:
        return f"{self.config.host}:{self.config.port}"

    @contextmanager
    def _connect(self, correlation_id: str = ""):
        conn = None
        lock = _get_device_lock(self.target_label)
        safe_target = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.target_label)
        lock_file = Path(tempfile.gettempdir()) / f"switch_auto_{safe_target}.lock"
        with lock:
            with lock_file.open("a+", encoding="utf-8") as flock_fp:
                fcntl.flock(flock_fp.fileno(), fcntl.LOCK_EX)
                try:
                    try:
                        params = self.config.to_netmiko_params()
                    except ValueError as exc:
                        msg = str(exc)
                        notify_event(
                            "ERROR",
                            "ssh_config",
                            msg,
                            webhook_url=self.config.webhook_url,
                            correlation_id=correlation_id,
                        )
                        raise SwitchAutomationError(msg, stage="config", correlation_id=correlation_id) from exc

                    try:
                        conn = ConnectHandler(**params)
                        conn.enable()
                    except NetmikoAuthenticationException as exc:
                        msg = (
                            f"Falha de autenticação SSH em {self.target_label}. "
                            "Verifique usuário, senha e enable secret no arquivo .env."
                        )
                        notify_event(
                            "ERROR",
                            "ssh_auth",
                            msg,
                            details={"error_type": type(exc).__name__},
                            webhook_url=self.config.webhook_url,
                            correlation_id=correlation_id,
                        )
                        raise SwitchAutomationError(msg, stage="transport", correlation_id=correlation_id) from exc
                    except NetmikoTimeoutException as exc:
                        msg = f"Timeout ao conectar em {self.target_label}: {exc}"
                        notify_event(
                            "ERROR",
                            "ssh_timeout",
                            msg,
                            webhook_url=self.config.webhook_url,
                            correlation_id=correlation_id,
                        )
                        raise SwitchAutomationError(msg, stage="transport", correlation_id=correlation_id) from exc
                    except Exception as exc:
                        msg = f"Erro de transporte SSH em {self.target_label}: {exc}"
                        notify_event(
                            "ERROR",
                            "ssh_error",
                            msg,
                            webhook_url=self.config.webhook_url,
                            correlation_id=correlation_id,
                        )
                        raise SwitchAutomationError(msg, stage="transport", correlation_id=correlation_id) from exc

                    try:
                        yield conn
                    finally:
                        if conn is not None:
                            try:
                                conn.disconnect()
                            except Exception:
                                pass
                finally:
                    fcntl.flock(flock_fp.fileno(), fcntl.LOCK_UN)

    def _read_state_from_conn(self, conn) -> dict:
        running_head = conn.send_command("show running-config | include ^hostname")
        cli_err = has_cli_error(running_head)
        if cli_err:
            raise SwitchAutomationError(
                f"Erro ao consultar hostname no switch: {cli_err}",
                stage="validation",
            )
        hostname = parse_hostname(running_head)
        if not hostname:
            raise SwitchAutomationError(
                "Leitura incompleta: não foi possível identificar o hostname em 'show running-config'.",
                stage="validation",
            )

        vlan_output = conn.send_command("show vlan brief")
        int_output = conn.send_command("show ip interface brief")
        try:
            vlans = parse_vlan_brief(vlan_output, strict=True)
            complete, comp_reason = check_vlan_table_completeness(vlans, mgmt_vlan_id=self.config.mgmt_vlan_id)
            if not complete:
                raise ValueError(comp_reason)
            interfaces = parse_ip_int_brief(int_output, strict=True)
        except ValueError as exc:
            raise SwitchAutomationError(str(exc), stage="validation") from exc

        return {
            "hostname": hostname,
            "vlans": vlans,
            "interfaces": interfaces,
            "raw_vlan_brief": vlan_output,
            "target": self.target_label,
            "queried_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        }

    def _save_backup_from_conn(self, conn, tag: str = "manual") -> tuple[Path, Path, str]:
        running = conn.send_command("show running-config")
        cli_err = has_cli_error(running)
        if cli_err:
            raise SwitchAutomationError(
                f"Erro ao coletar running-config para backup: {cli_err}",
                stage="backup",
            )

        hostname = parse_hostname(running)
        if not running or not running.strip() or not hostname or "end" not in running.splitlines()[-5:]:
            raise SwitchAutomationError(
                "Backup abortado: resposta de 'show running-config' vazia ou incompleta.",
                stage="backup",
            )

        vlan_output = conn.send_command("show vlan brief")
        try:
            vlans = parse_vlan_brief(vlan_output, strict=True)
        except ValueError as exc:
            raise SwitchAutomationError(
                f"Backup abortado: falha ao coletar estado das VLANs ({exc}).",
                stage="backup",
            ) from exc

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        unique_suffix = uuid.uuid4().hex[:6]
        stem = f"{hostname}_{tag}_{timestamp}_{unique_suffix}"
        backup_path = BACKUPS_DIR / f"{stem}.cfg"
        manifest_path = BACKUPS_DIR / f"{stem}.manifest.json"

        raw_bytes = running.encode("utf-8")
        digest = hashlib.sha256(raw_bytes).hexdigest()
        manifest = {
            "hostname": hostname,
            "target": self.target_label,
            "tag": tag,
            "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "backup_file": backup_path.name,
            "sanitized": False,
            "sha256": digest,
            "size_bytes": len(raw_bytes),
            "vlans": vlans,
            "vlan_storage_note": (
                "No Cisco IOS/IOL, o banco de VLANs (vlan.dat) e armazenado separadamente do running-config/startup-config; "
                "este manifesto registra o snapshot das VLANs para rastreabilidade."
            ),
        }
        try:
            _atomic_write_text(backup_path, running)
            _atomic_write_text(manifest_path, json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        except Exception as exc:
            backup_path.unlink(missing_ok=True)
            manifest_path.unlink(missing_ok=True)
            raise SwitchAutomationError(
                f"Falha ao gravar par backup/manifesto: {exc}",
                stage="backup",
            ) from exc
        return backup_path, manifest_path, hostname

    def _read_startup_interface_section(self, conn, interface_name: str) -> str:
        section = conn.send_command(f"show startup-config | section interface {interface_name}")
        if not section or not section.strip() or has_cli_error(section):
            return conn.send_command("show startup-config")
        return section

    def _confirm_vlan_absent_on_switch(self, conn, vlan_id: int) -> None:
        """Executa segunda consulta independente (show vlan id) antes de confirmar ausencia."""
        vlan_id_out = conn.send_command(f"show vlan id {vlan_id}")
        absent_ok, reason = parse_vlan_id_not_found(vlan_id_out, vlan_id)
        if not absent_ok:
            raise SwitchAutomationError(
                f"Resultado inconclusivo ao confirmar ausência da VLAN {vlan_id}: {reason}",
                stage="validation",
            )

    def _save_and_verify_persistence(
        self,
        conn,
        expected_hostname: str | None = None,
        expected_vlan_id: int | None = None,
        expected_interface: str = "",
        expect_vlan_removed: bool = False,
    ) -> tuple[str, bool, str, str]:
        try:
            save_out = conn.save_config()
        except Exception as exc:
            raise SwitchAutomationError(
                f"Falha ao gravar configuração em NVRAM (write memory): {exc}",
                stage="persistence",
            ) from exc

        if not save_out or not str(save_out).strip():
            raise SwitchAutomationError(
                "Falha ao confirmar gravação: resposta vazia do comando de gravação.",
                stage="persistence",
            )

        save_err = has_cli_error(save_out)
        if save_err or ("invalid" in save_out.lower()) or ("error" in save_out.lower()):
            raise SwitchAutomationError(
                f"Gravação em NVRAM rejeitada pelo switch: {save_err or save_out.strip()}",
                stage="persistence",
            )

        if "[ok]" not in save_out.lower() and "bytes" not in save_out.lower():
            raise SwitchAutomationError(
                f"Resposta inesperada ao gravar configuração (sem confirmação [OK]): {save_out.strip()}",
                stage="persistence",
            )

        if expected_hostname is not None:
            startup_head = conn.send_command("show startup-config | include ^hostname")
            startup_err = has_cli_error(startup_head)
            if startup_err:
                raise SwitchAutomationError(
                    f"Não foi possível confirmar startup-config após gravação: {startup_err}",
                    stage="persistence",
                )
            startup_host = parse_hostname(startup_head)
            if startup_host != expected_hostname:
                raise SwitchAutomationError(
                    f"Falha de persistência: startup-config retornou hostname '{startup_host or '(vazio)'}', "
                    f"esperado '{expected_hostname}'.",
                    stage="persistence",
                )
            return save_out, True, "confirmada", "Persistido e confirmado em startup-config (NVRAM)."

        if expected_vlan_id is not None:
            if expected_interface and not expect_vlan_removed:
                startup_iface = self._read_startup_interface_section(conn, expected_interface)
                ok_iface, reason_iface = check_interface_vlan_in_config(
                    startup_iface,
                    expected_interface,
                    expected_vlan_id,
                )
                if not ok_iface:
                    raise SwitchAutomationError(
                        f"Falha de persistência em startup-config: {reason_iface}",
                        stage="persistence",
                    )
                return (
                    save_out,
                    False,
                    "parcial_startup_confirmado_vlan_dat_nao_verificado",
                    (
                        f"{reason_iface} Porém o banco de VLANs (vlan.dat em modo VTP Server) "
                        "não é inspecionável via show startup-config; persistência do banco não verificada."
                    ),
                )
            return (
                save_out,
                False,
                "nao_verificada",
                "Configuração gravada em NVRAM; em modo VTP Server o banco de VLANs (vlan.dat) "
                "é armazenado separadamente e sua persistência não é verificável apenas pelo startup-config.",
            )

        return save_out, True, "confirmada", "Persistido em startup-config (NVRAM)."

    def _probe_state_after_error(self) -> dict | None:
        try:
            with self._connect() as conn:
                return self._read_state_from_conn(conn)
        except Exception:
            return None

    def _resolve_canonical_interface(self, interface: str, switch_interfaces: list[str]) -> str:
        raw = interface.strip()
        if not raw:
            return ""
        target_short = short_interface_name(raw).lower()
        for iface in switch_interfaces:
            if iface.lower() == raw.lower() or short_interface_name(iface).lower() == target_short:
                return iface
        raise SwitchAutomationError(
            f"Interface '{raw}' não encontrada no switch. Disponíveis: {', '.join(switch_interfaces)}.",
            stage="validation",
        )

    def create_backup(self, tag: str = "manual") -> dict:
        cid = uuid.uuid4().hex[:8]
        with self._connect(correlation_id=cid) as conn:
            backup_path, manifest_path, hostname = self._save_backup_from_conn(conn, tag=tag)

        notify_event(
            "INFO",
            "backup",
            f"Backup salvo em {backup_path.name}",
            details={"hostname": hostname, "file": backup_path.name, "manifest": manifest_path.name},
            webhook_url=self.config.webhook_url,
            correlation_id=cid,
        )
        return {
            "correlation_id": cid,
            "hostname": hostname,
            "backup_path": str(backup_path),
            "manifest_path": str(manifest_path),
        }

    def get_state(self) -> dict:
        cid = uuid.uuid4().hex[:8]
        with self._connect(correlation_id=cid) as conn:
            return self._read_state_from_conn(conn)

    def configure_hostname(self, new_hostname: str) -> dict:
        cid = uuid.uuid4().hex[:8]
        new_hostname = new_hostname.strip()
        valid, reason = validate_hostname(new_hostname)
        if not valid:
            notify_event(
                "WARNING",
                "validacao_hostname",
                f"Hostname inválido '{new_hostname}': {reason}",
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(reason, stage="validation", correlation_id=cid)

        stages = {
            "backup_created": False,
            "applied": False,
            "validated_running": False,
            "saved_startup": False,
            "persisted": False,
        }
        backup_path: Path | None = None

        try:
            with self._connect(correlation_id=cid) as conn:
                state = self._read_state_from_conn(conn)
                old_hostname = state["hostname"]
                startup_head = conn.send_command("show startup-config | include ^hostname")
                startup_host = parse_hostname(startup_head)

                if old_hostname == new_hostname:
                    if startup_host == new_hostname:
                        notify_event(
                            "INFO",
                            "hostname_idempotente",
                            f"Hostname '{new_hostname}' já está ativo e confirmado em startup-config; nenhuma escrita necessária.",
                            details={"hostname": new_hostname, "persistence_status": "confirmada"},
                            webhook_url=self.config.webhook_url,
                            correlation_id=cid,
                        )
                        return {
                            "correlation_id": cid,
                            "operational_compliant": True,
                            "changed": False,
                            "old_hostname": old_hostname,
                            "new_hostname": new_hostname,
                            "backup_path": "",
                            "cli_output": "",
                            "validated": True,
                            "saved_startup": False,
                            "persisted": True,
                            "persistence_status": "confirmada",
                            "persistence_note": "Hostname ativo e startup-config já estão alinhados.",
                            "stages": {
                                "backup_created": False,
                                "applied": False,
                                "validated_running": True,
                                "saved_startup": False,
                                "persisted": True,
                            },
                        }

                    note_div = (
                        f"Estado operacional já possui hostname '{new_hostname}', mas startup-config diverge "
                        f"(encontrado: '{startup_host or '(vazio)'}'). Nenhuma escrita redundante foi emitida."
                    )
                    notify_event(
                        "WARNING",
                        "hostname_persistencia_divergente",
                        note_div,
                        details={"hostname": new_hostname, "startup_hostname": startup_host, "persistence_status": "divergente"},
                        webhook_url=self.config.webhook_url,
                        correlation_id=cid,
                    )
                    return {
                        "correlation_id": cid,
                        "operational_compliant": True,
                        "changed": False,
                        "old_hostname": old_hostname,
                        "new_hostname": new_hostname,
                        "backup_path": "",
                        "cli_output": "",
                        "validated": True,
                        "saved_startup": False,
                        "persisted": False,
                        "persistence_status": "divergente",
                        "persistence_note": note_div,
                        "stages": {
                            "backup_created": False,
                            "applied": False,
                            "validated_running": True,
                            "saved_startup": False,
                            "persisted": False,
                        },
                    }

                backup_path, manifest_path, _ = self._save_backup_from_conn(conn, tag="pre_hostname")
                stages["backup_created"] = True

                cli_output = ""
                if old_hostname != new_hostname:
                    cli_output = conn.send_config_set([f"hostname {new_hostname}"], cmd_verify=False)
                    cli_err = has_cli_error(cli_output)
                    if cli_err:
                        raise SwitchAutomationError(
                            f"Erro CLI ao aplicar hostname '{new_hostname}': {cli_err}",
                            stage="configuration",
                            correlation_id=cid,
                            stages=stages,
                        )
                    conn.set_base_prompt()
                    stages["applied"] = True

                check_out = conn.send_command("show running-config | include ^hostname")
                applied_host = parse_hostname(check_out)
                if applied_host != new_hostname:
                    raise SwitchAutomationError(
                        f"Falha na validação em running-config antes da gravação: esperado '{new_hostname}', "
                        f"encontrado '{applied_host or '(vazio)'}'.",
                        stage="validation",
                        correlation_id=cid,
                        stages=stages,
                    )
                stages["validated_running"] = True

                _, persisted, persistence_status, persistence_note = self._save_and_verify_persistence(
                    conn,
                    expected_hostname=new_hostname,
                )
                stages["saved_startup"] = True
                stages["persisted"] = persisted

        except SwitchAutomationError as exc:
            if stages["applied"] and not stages["saved_startup"]:
                recovered = self._probe_state_after_error()
                detail = {"stages": stages, "recovered_hostname": recovered.get("hostname") if recovered else None}
            else:
                detail = {"stages": stages}
            if backup_path:
                detail["backup"] = backup_path.name
            notify_event(
                "ERROR",
                "hostname_falha",
                str(exc),
                details=detail,
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise
        except Exception as exc:
            recovered = self._probe_state_after_error() if stages["applied"] else None
            msg = f"Falha parcial durante alteração de hostname (estágios: {stages}): {exc}"
            if recovered:
                msg += f" Estado atual observado após reconexão: hostname='{recovered['hostname']}'."
            notify_event(
                "ERROR",
                "hostname_falha_parcial",
                msg,
                details={"stages": stages, "backup": backup_path.name if backup_path else ""},
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(msg, stage="partial_failure", correlation_id=cid, stages=stages) from exc

        msg = f"Hostname '{new_hostname}' validado e persistido (anterior: '{old_hostname}')."
        notify_event(
            "INFO",
            "hostname_alterado",
            msg,
            details={
                "old": old_hostname,
                "new": new_hostname,
                "backup": backup_path.name if backup_path else "",
                "manifest": manifest_path.name,
                "stages": stages,
            },
            webhook_url=self.config.webhook_url,
            correlation_id=cid,
        )
        return {
            "correlation_id": cid,
            "operational_compliant": True,
            "changed": True,
            "old_hostname": old_hostname,
            "new_hostname": new_hostname,
            "backup_path": str(backup_path),
            "manifest_path": str(manifest_path),
            "cli_output": cli_output,
            "validated": True,
            "saved_startup": True,
            "persisted": persisted,
            "persistence_status": persistence_status,
            "persistence_note": persistence_note,
            "stages": stages,
        }

    def configure_vlan(
        self,
        vlan_id: int,
        vlan_name: str,
        interface: str = "",
    ) -> dict:
        cid = uuid.uuid4().hex[:8]
        vlan_name = vlan_name.strip()
        ok_id, msg_id = validate_vlan_id(vlan_id, mgmt_vlan_id=self.config.mgmt_vlan_id)
        if not ok_id:
            notify_event("WARNING", "validacao_vlan", msg_id, webhook_url=self.config.webhook_url, correlation_id=cid)
            raise SwitchAutomationError(msg_id, stage="validation", correlation_id=cid)

        ok_name, msg_name = validate_vlan_name(vlan_name)
        if not ok_name:
            notify_event("WARNING", "validacao_vlan", msg_name, webhook_url=self.config.webhook_url, correlation_id=cid)
            raise SwitchAutomationError(msg_name, stage="validation", correlation_id=cid)

        stages = {
            "backup_created": False,
            "applied": False,
            "validated_running": False,
            "saved_startup": False,
            "persisted": False,
        }
        backup_path: Path | None = None

        try:
            with self._connect(correlation_id=cid) as conn:
                state = self._read_state_from_conn(conn)
                hostname = state["hostname"]
                canonical_iface = self._resolve_canonical_interface(interface, state["interfaces"])
                iface_short = short_interface_name(canonical_iface) if canonical_iface else ""

                if iface_short.lower() == "et0/0" and vlan_id != self.config.mgmt_vlan_id:
                    msg = (
                        "A interface de gerência Ethernet0/0 conecta o switch à rede SSH; "
                        "alocar outra VLAN nela interromperia o acesso."
                    )
                    notify_event(
                        "WARNING",
                        "protecao_gerencia",
                        msg,
                        webhook_url=self.config.webhook_url,
                        correlation_id=cid,
                    )
                    raise SwitchAutomationError(msg, stage="validation", correlation_id=cid)

                existing = next((v for v in state["vlans"] if v["id"] == vlan_id), None)
                existing_ports = (
                    {short_interface_name(p) for p in existing.get("ports", "").split(",") if p.strip()}
                    if existing
                    else set()
                )
                need_vlan_cmd = (
                    existing is None
                    or existing["name"] != vlan_name
                    or existing["status"] != "active"
                )
                need_iface_cmd = bool(iface_short and iface_short not in existing_ports)

                if not need_vlan_cmd and not need_iface_cmd:
                    if canonical_iface:
                        startup_iface = self._read_startup_interface_section(conn, canonical_iface)
                        ok_iface, reason_iface = check_interface_vlan_in_config(
                            startup_iface,
                            canonical_iface,
                            vlan_id,
                        )
                        if not ok_iface:
                            p_status = "divergente"
                            p_note = (
                                f"Estado operacional da VLAN {vlan_id} está conforme, porém startup-config diverge: "
                                f"{reason_iface} Nenhuma gravação redundante foi emitida."
                            )
                            notify_event(
                                "WARNING",
                                "vlan_persistencia_divergente",
                                p_note,
                                details={"vlan_id": vlan_id, "interface": iface_short, "persistence_status": p_status},
                                webhook_url=self.config.webhook_url,
                                correlation_id=cid,
                            )
                        else:
                            p_status = "parcial_startup_confirmado_vlan_dat_nao_verificado"
                            p_note = (
                                f"Estado operacional conforme e {reason_iface} "
                                "Persistência do banco de VLANs (vlan.dat em modo VTP Server) não é verificável apenas pelo startup-config."
                            )
                            notify_event(
                                "INFO",
                                "vlan_idempotente",
                                p_note,
                                details={"vlan_id": vlan_id, "name": vlan_name, "interface": iface_short, "persistence_status": p_status},
                                webhook_url=self.config.webhook_url,
                                correlation_id=cid,
                            )
                    else:
                        p_status = "nao_verificada"
                        p_note = (
                            f"VLAN {vlan_id} ({vlan_name}) já está ativa no estado operacional; "
                            "persistência do banco de VLANs (vlan.dat em modo VTP Server) não verificada via startup-config."
                        )
                        notify_event(
                            "INFO",
                            "vlan_idempotente",
                            p_note,
                            details={"vlan_id": vlan_id, "name": vlan_name, "persistence_status": p_status},
                            webhook_url=self.config.webhook_url,
                            correlation_id=cid,
                        )
                    return {
                        "correlation_id": cid,
                        "operational_compliant": True,
                        "changed": False,
                        "vlan": existing,
                        "backup_path": "",
                        "cli_output": "",
                        "validated": True,
                        "saved_startup": False,
                        "persisted": False,
                        "persistence_status": p_status,
                        "persistence_note": p_note,
                        "stages": {
                            "backup_created": False,
                            "applied": False,
                            "validated_running": True,
                            "saved_startup": False,
                            "persisted": False,
                        },
                    }

                commands: list[str] = []
                if need_vlan_cmd:
                    commands.extend([f"vlan {vlan_id}", f"name {vlan_name}", "exit"])
                if need_iface_cmd:
                    commands.extend(
                        [
                            f"interface {canonical_iface}",
                            "switchport mode access",
                            f"switchport access vlan {vlan_id}",
                            "no shutdown",
                            "exit",
                        ]
                    )

                backup_path, manifest_path, _ = self._save_backup_from_conn(conn, tag=f"pre_vlan_{vlan_id}")
                stages["backup_created"] = True

                has_non_ascii = any(ord(ch) > 127 for cmd in commands for ch in cmd)
                cli_output = conn.send_config_set(commands, cmd_verify=not has_non_ascii)
                cli_err = has_cli_error(cli_output)
                if cli_err:
                    raise SwitchAutomationError(
                        f"Erro CLI ao configurar VLAN {vlan_id}: {cli_err}",
                        stage="configuration",
                        correlation_id=cid,
                        stages=stages,
                    )
                stages["applied"] = True

                vlan_brief = conn.send_command("show vlan brief")
                vlans = parse_vlan_brief(vlan_brief, strict=True)
                complete, comp_reason = check_vlan_table_completeness(vlans, mgmt_vlan_id=self.config.mgmt_vlan_id)
                if not complete:
                    raise SwitchAutomationError(
                        f"Leitura pós-configuração incompleta antes de salvar: {comp_reason}",
                        stage="validation",
                        correlation_id=cid,
                        stages=stages,
                    )
                target = next((v for v in vlans if v["id"] == vlan_id), None)
                if not target or target["name"] != vlan_name or target["status"] != "active":
                    raise SwitchAutomationError(
                        f"Validação em running-config falhou antes de salvar para VLAN {vlan_id} ({vlan_name}). "
                        f"Estado encontrado: {target}",
                        stage="validation",
                        correlation_id=cid,
                        stages=stages,
                    )

                assigned_ports = {
                    short_interface_name(p) for p in target["ports"].split(",") if p.strip()
                }
                if iface_short and iface_short not in assigned_ports:
                    raise SwitchAutomationError(
                        f"VLAN {vlan_id} criada, mas a porta {iface_short} não apareceu associada "
                        f"em 'show vlan brief' ({target['ports']}).",
                        stage="validation",
                        correlation_id=cid,
                        stages=stages,
                    )
                stages["validated_running"] = True

                _, persisted, persistence_status, persistence_note = self._save_and_verify_persistence(
                    conn,
                    expected_vlan_id=vlan_id,
                    expected_interface=canonical_iface if canonical_iface else "",
                )
                stages["saved_startup"] = True
                stages["persisted"] = persisted

        except SwitchAutomationError as exc:
            detail = {"stages": stages}
            if backup_path:
                detail["backup"] = backup_path.name
            notify_event(
                "ERROR",
                "vlan_falha",
                str(exc),
                details=detail,
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise
        except Exception as exc:
            recovered = self._probe_state_after_error() if stages["applied"] else None
            msg = f"Falha parcial durante configuração da VLAN {vlan_id} (estágios: {stages}): {exc}"
            if recovered:
                msg += f" Estado atual observado: {len(recovered['vlans'])} VLANs."
            notify_event(
                "ERROR",
                "vlan_falha_parcial",
                msg,
                details={"stages": stages, "backup": backup_path.name if backup_path else ""},
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(msg, stage="partial_failure", correlation_id=cid, stages=stages) from exc

        msg = f"VLAN {vlan_id} ({vlan_name}) configurada, validada e salva no switch {hostname}."
        if iface_short:
            msg += f" Porta associada: {iface_short}."

        notify_event(
            "INFO",
            "vlan_configurada",
            msg,
            details={
                "vlan_id": vlan_id,
                "name": vlan_name,
                "interface": iface_short,
                "backup": backup_path.name,
                "manifest": manifest_path.name,
                "stages": stages,
            },
            webhook_url=self.config.webhook_url,
            correlation_id=cid,
        )
        return {
            "correlation_id": cid,
            "operational_compliant": True,
            "changed": True,
            "vlan": target,
            "backup_path": str(backup_path),
            "manifest_path": str(manifest_path),
            "cli_output": cli_output,
            "validated": True,
            "saved_startup": True,
            "persisted": persisted,
            "persistence_status": persistence_status,
            "persistence_note": persistence_note,
            "stages": stages,
        }

    def remove_vlan(self, vlan_id: int) -> dict:
        cid = uuid.uuid4().hex[:8]
        ok_id, msg_id = validate_vlan_id(
            vlan_id,
            mgmt_vlan_id=self.config.mgmt_vlan_id,
            for_removal=True,
        )
        if not ok_id:
            notify_event(
                "WARNING",
                "validacao_remocao_vlan",
                msg_id,
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(msg_id, stage="validation", correlation_id=cid)

        stages = {
            "backup_created": False,
            "applied": False,
            "validated_running": False,
            "saved_startup": False,
            "persisted": False,
        }
        backup_path: Path | None = None

        try:
            with self._connect(correlation_id=cid) as conn:
                state = self._read_state_from_conn(conn)
                hostname = state["hostname"]
                if not any(v["id"] == vlan_id for v in state["vlans"]):
                    self._confirm_vlan_absent_on_switch(conn, vlan_id)
                    startup_full = conn.send_command("show startup-config")
                    refs = find_interfaces_with_access_vlan(startup_full, vlan_id) if startup_full and not has_cli_error(startup_full) else []
                    if refs:
                        p_status = "divergente"
                        p_note = (
                            f"VLAN {vlan_id} ausente no estado ativo, mas startup-config ainda referencia "
                            f"a VLAN nas interfaces {', '.join(refs)}. Nenhuma gravação redundante foi emitida."
                        )
                        notify_event(
                            "WARNING",
                            "vlan_remocao_persistencia_divergente",
                            p_note,
                            details={"vlan_id": vlan_id, "interfaces": refs, "persistence_status": p_status},
                            webhook_url=self.config.webhook_url,
                            correlation_id=cid,
                        )
                    else:
                        p_status = "nao_verificada"
                        p_note = (
                            f"VLAN {vlan_id} já ausente no estado ativo (confirmado por leitura independente); "
                            "persistência do banco vlan.dat não é verificável apenas pelo startup-config."
                        )
                        notify_event(
                            "INFO",
                            "vlan_remocao_idempotente",
                            p_note,
                            details={"vlan_id": vlan_id, "persistence_status": p_status},
                            webhook_url=self.config.webhook_url,
                            correlation_id=cid,
                        )
                    return {
                        "correlation_id": cid,
                        "operational_compliant": True,
                        "changed": False,
                        "removed_vlan_id": vlan_id,
                        "backup_path": "",
                        "cli_output": "",
                        "validated": True,
                        "saved_startup": False,
                        "persisted": False,
                        "persistence_status": p_status,
                        "persistence_note": p_note,
                        "stages": {
                            "backup_created": False,
                            "applied": False,
                            "validated_running": True,
                            "saved_startup": False,
                            "persisted": False,
                        },
                    }

                backup_path, manifest_path, _ = self._save_backup_from_conn(conn, tag=f"pre_del_vlan_{vlan_id}")
                stages["backup_created"] = True

                cli_output = conn.send_config_set([f"no vlan {vlan_id}"])
                cli_err = has_cli_error(cli_output)
                if cli_err:
                    raise SwitchAutomationError(
                        f"Erro CLI ao remover VLAN {vlan_id}: {cli_err}",
                        stage="configuration",
                        correlation_id=cid,
                        stages=stages,
                    )
                stages["applied"] = True

                vlan_brief = conn.send_command("show vlan brief")
                vlans = parse_vlan_brief(vlan_brief, strict=True)
                complete, comp_reason = check_vlan_table_completeness(vlans, mgmt_vlan_id=self.config.mgmt_vlan_id)
                if not complete:
                    raise SwitchAutomationError(
                        f"Resultado inconclusivo após remoção da VLAN {vlan_id}: {comp_reason}",
                        stage="validation",
                        correlation_id=cid,
                        stages=stages,
                    )
                if any(v["id"] == vlan_id for v in vlans):
                    raise SwitchAutomationError(
                        f"Validação falhou antes de salvar: a VLAN {vlan_id} ainda consta em 'show vlan brief'.",
                        stage="validation",
                        correlation_id=cid,
                        stages=stages,
                    )
                self._confirm_vlan_absent_on_switch(conn, vlan_id)
                stages["validated_running"] = True

                _, persisted, persistence_status, persistence_note = self._save_and_verify_persistence(
                    conn,
                    expected_vlan_id=vlan_id,
                    expect_vlan_removed=True,
                )
                stages["saved_startup"] = True
                stages["persisted"] = persisted

        except SwitchAutomationError as exc:
            detail = {"stages": stages}
            if backup_path:
                detail["backup"] = backup_path.name
            notify_event(
                "ERROR",
                "vlan_remocao_falha",
                str(exc),
                details=detail,
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise
        except Exception as exc:
            recovered = self._probe_state_after_error() if stages["applied"] else None
            msg = f"Falha parcial ao remover VLAN {vlan_id} (estágios: {stages}): {exc}"
            if recovered:
                msg += f" Estado atual observado: {len(recovered['vlans'])} VLANs."
            notify_event(
                "ERROR",
                "vlan_remocao_falha_parcial",
                msg,
                details={"stages": stages, "backup": backup_path.name if backup_path else ""},
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(msg, stage="partial_failure", correlation_id=cid, stages=stages) from exc

        msg = f"VLAN {vlan_id} removida, validada e gravada no switch {hostname}."
        notify_event(
            "INFO",
            "vlan_removida",
            msg,
            details={
                "vlan_id": vlan_id,
                "backup": backup_path.name,
                "manifest": manifest_path.name,
                "stages": stages,
            },
            webhook_url=self.config.webhook_url,
            correlation_id=cid,
        )
        return {
            "correlation_id": cid,
            "operational_compliant": True,
            "changed": True,
            "removed_vlan_id": vlan_id,
            "backup_path": str(backup_path),
            "manifest_path": str(manifest_path),
            "cli_output": cli_output,
            "validated": True,
            "saved_startup": True,
            "persisted": persisted,
            "persistence_status": persistence_status,
            "persistence_note": persistence_note,
            "stages": stages,
        }

    def send_backup_to_tftp_from_switch(
        self,
        tftp_server: str,
        remote_filename: str = "",
    ) -> dict:
        cid = uuid.uuid4().hex[:8]
        server = tftp_server.strip()
        if not server:
            raise SwitchAutomationError("Informe o IP ou hostname do servidor TFTP.", stage="validation", correlation_id=cid)

        with self._connect(correlation_id=cid) as conn:
            backup_path, manifest_path, hostname = self._save_backup_from_conn(conn, tag="tftp")
            filename = remote_filename.strip() or backup_path.name

            cmd = f"copy running-config tftp://{server}/{filename}"
            output = conn.send_command_timing(cmd, read_timeout=20)
            for _ in range(3):
                if "Address or name of remote host" in output or "Destination filename" in output:
                    output += conn.send_command_timing("\n", read_timeout=20)
                else:
                    break

        if "bytes copied" not in output.lower():
            extra = ""
            if "insecure configurations are not permitted" in output.lower():
                extra = " (Dica: este IOS-XE bloqueia TFTP direto em modo seguro; use o modo 'Pela Aplicação Python' ou habilite 'system mode insecure' no switch.)"
            msg = f"Falha ao enviar backup do switch para TFTP ({server}): {output.strip()}{extra}"
            notify_event(
                "ERROR",
                "backup_tftp_switch",
                msg,
                details={"server": server, "filename": filename},
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(msg, stage="backup", correlation_id=cid)

        msg = f"Backup '{filename}' enviado direto do switch {hostname} para TFTP {server}."
        notify_event(
            "INFO",
            "backup_tftp_switch",
            msg,
            details={
                "server": server,
                "filename": filename,
                "local_backup": backup_path.name,
                "manifest": manifest_path.name,
            },
            webhook_url=self.config.webhook_url,
            correlation_id=cid,
        )
        return {
            "correlation_id": cid,
            "mode": "switch",
            "server": server,
            "filename": filename,
            "local_backup": str(backup_path),
            "manifest_path": str(manifest_path),
            "cli_output": output,
        }

    def send_backup_file_to_tftp(
        self,
        backup_path: Path,
        tftp_server: str,
        tftp_port: int = 69,
        remote_filename: str = "",
    ) -> dict:
        cid = uuid.uuid4().hex[:8]
        server = tftp_server.strip()
        filename = remote_filename.strip() or backup_path.name
        try:
            sent_bytes = upload_file_tftp(
                backup_path,
                server_ip=server,
                port=int(tftp_port),
                remote_filename=filename,
            )
        except TftpUploadError as exc:
            msg = str(exc)
            notify_event(
                "ERROR",
                "backup_tftp_app",
                msg,
                details={"server": server, "port": tftp_port, "filename": filename},
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(msg, stage="backup", correlation_id=cid) from exc

        msg = f"Backup '{filename}' ({sent_bytes} bytes) enviado pela aplicação para TFTP {server}:{tftp_port}."
        notify_event(
            "INFO",
            "backup_tftp_app",
            msg,
            details={"server": server, "port": tftp_port, "filename": filename, "bytes": sent_bytes},
            webhook_url=self.config.webhook_url,
            correlation_id=cid,
        )
        return {
            "correlation_id": cid,
            "mode": "app",
            "server": server,
            "port": int(tftp_port),
            "filename": filename,
            "bytes": sent_bytes,
        }

    def validate_compliance(
        self,
        expected_hostname: str,
        expected_vlans: list[dict],
        check_unexpected_vlans: bool = True,
    ) -> dict:
        cid = uuid.uuid4().hex[:8]
        state = self.get_state()
        try:
            divergences = check_compliance(
                current_state=state,
                expected_hostname=expected_hostname,
                expected_vlans=expected_vlans,
                mgmt_vlan_id=self.config.mgmt_vlan_id,
                check_unexpected_vlans=check_unexpected_vlans,
            )
        except ValueError as exc:
            msg = str(exc)
            notify_event(
                "ERROR",
                "validacao_conformidade",
                msg,
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
            raise SwitchAutomationError(msg, stage="validation", correlation_id=cid) from exc

        if divergences:
            notify_event(
                "WARNING",
                "validacao_conformidade",
                f"{len(divergences)} divergência(s) detectada(s) no switch {state['hostname']}.",
                details={"target": state["target"], "divergences": divergences},
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )
        else:
            notify_event(
                "INFO",
                "validacao_conformidade",
                f"Switch {state['hostname']} em conformidade com a configuração desejada.",
                details={"target": state["target"]},
                webhook_url=self.config.webhook_url,
                correlation_id=cid,
            )

        return {
            "correlation_id": cid,
            "compliant": len(divergences) == 0,
            "state": state,
            "divergences": divergences,
            "checked_at": state["queried_at"],
            "expected_hostname": expected_hostname.strip(),
            "expected_vlans": expected_vlans,
        }
