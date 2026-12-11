from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from netmiko import ConnectHandler
from netmiko.exceptions import NetmikoAuthenticationException, NetmikoTimeoutException

from src.alerts import notify_event
from src.config import BACKUPS_DIR, SwitchConfig
from src.tftp_client import TftpUploadError, upload_file_tftp
from src.validators import (
    check_compliance,
    parse_hostname,
    parse_ip_int_brief,
    parse_vlan_brief,
    short_interface_name,
    validate_hostname,
    validate_vlan_id,
    validate_vlan_name,
)

BACKUPS_DIR.mkdir(parents=True, exist_ok=True)


class SwitchAutomationError(Exception):
    pass


class CiscoSwitchClient:
    def __init__(self, config: SwitchConfig):
        self.config = config

    @contextmanager
    def _connect(self):
        conn = None
        try:
            conn = ConnectHandler(**self.config.to_netmiko_params())
            conn.enable()
            yield conn
        except NetmikoAuthenticationException as exc:
            msg = f"Falha de autenticacao SSH em {self.config.host}:{self.config.port}: {exc}"
            notify_event("ERROR", "ssh_auth", msg, webhook_url=self.config.webhook_url)
            raise SwitchAutomationError(msg) from exc
        except NetmikoTimeoutException as exc:
            msg = f"Timeout ao conectar em {self.config.host}:{self.config.port}: {exc}"
            notify_event("ERROR", "ssh_timeout", msg, webhook_url=self.config.webhook_url)
            raise SwitchAutomationError(msg) from exc
        except SwitchAutomationError:
            raise
        except Exception as exc:
            msg = f"Erro de comunicacao com o switch: {exc}"
            notify_event("ERROR", "ssh_error", msg, webhook_url=self.config.webhook_url)
            raise SwitchAutomationError(msg) from exc
        finally:
            if conn is not None:
                conn.disconnect()

    def _save_backup_from_conn(self, conn, tag: str = "manual") -> tuple[Path, str]:
        running = conn.send_command("show running-config")
        hostname = parse_hostname(running) or "switch"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = BACKUPS_DIR / f"{hostname}_{tag}_{timestamp}.cfg"
        backup_path.write_text(running, encoding="utf-8")
        return backup_path, hostname

    def create_backup(self, tag: str = "manual") -> dict:
        with self._connect() as conn:
            backup_path, hostname = self._save_backup_from_conn(conn, tag=tag)

        notify_event(
            "INFO",
            "backup",
            f"Backup salvo em {backup_path.name}",
            details={"hostname": hostname, "file": str(backup_path)},
            webhook_url=self.config.webhook_url,
        )
        return {"hostname": hostname, "backup_path": str(backup_path)}

    def get_state(self) -> dict:
        with self._connect() as conn:
            running_head = conn.send_command("show running-config | include ^hostname")
            vlan_output = conn.send_command("show vlan brief")
            int_output = conn.send_command("show ip interface brief")

        hostname = parse_hostname(running_head) or "Desconhecido"
        vlans = parse_vlan_brief(vlan_output)
        interfaces = parse_ip_int_brief(int_output)
        return {
            "hostname": hostname,
            "vlans": vlans,
            "interfaces": interfaces,
            "raw_vlan_brief": vlan_output,
        }

    def configure_hostname(self, new_hostname: str) -> dict:
        new_hostname = new_hostname.strip()
        valid, reason = validate_hostname(new_hostname)
        if not valid:
            notify_event(
                "WARNING",
                "validacao_hostname",
                f"Hostname invalido '{new_hostname}': {reason}",
                webhook_url=self.config.webhook_url,
            )
            raise SwitchAutomationError(reason)

        with self._connect() as conn:
            backup_path, old_hostname = self._save_backup_from_conn(conn, tag="pre_hostname")
            output = conn.send_config_set([f"hostname {new_hostname}"], cmd_verify=False)
            conn.set_base_prompt()
            conn.save_config()

            check_out = conn.send_command("show running-config | include ^hostname")
            applied = parse_hostname(check_out)

        if applied != new_hostname:
            msg = (
                f"Falha na validacao pos-configuracao: esperado '{new_hostname}', "
                f"encontrado '{applied}'."
            )
            notify_event(
                "ERROR",
                "hostname_validacao",
                msg,
                details={"backup": str(backup_path)},
                webhook_url=self.config.webhook_url,
            )
            raise SwitchAutomationError(msg)

        msg = f"Hostname alterado de '{old_hostname}' para '{applied}' e validado."
        notify_event(
            "INFO",
            "hostname_alterado",
            msg,
            details={"old": old_hostname, "new": applied, "backup": str(backup_path)},
            webhook_url=self.config.webhook_url,
        )
        return {
            "old_hostname": old_hostname,
            "new_hostname": applied,
            "backup_path": str(backup_path),
            "cli_output": output,
            "validated": True,
        }

    def configure_vlan(
        self,
        vlan_id: int,
        vlan_name: str,
        interface: str = "",
    ) -> dict:
        vlan_name = vlan_name.strip()
        ok_id, msg_id = validate_vlan_id(vlan_id, mgmt_vlan_id=self.config.mgmt_vlan_id)
        if not ok_id:
            notify_event(
                "WARNING",
                "validacao_vlan",
                msg_id,
                webhook_url=self.config.webhook_url,
            )
            raise SwitchAutomationError(msg_id)

        ok_name, msg_name = validate_vlan_name(vlan_name)
        if not ok_name:
            notify_event(
                "WARNING",
                "validacao_vlan",
                msg_name,
                webhook_url=self.config.webhook_url,
            )
            raise SwitchAutomationError(msg_name)

        iface_clean = interface.strip()
        iface_short = short_interface_name(iface_clean)
        if iface_short.lower() == "et0/0" and vlan_id != self.config.mgmt_vlan_id:
            msg = (
                "A interface Ethernet0/0 conecta o switch a rede de gerencia SSH; "
                "alocar outra VLAN nela interromperia o acesso."
            )
            notify_event("WARNING", "protecao_gerencia", msg, webhook_url=self.config.webhook_url)
            raise SwitchAutomationError(msg)

        commands = [f"vlan {vlan_id}", f"name {vlan_name}", "exit"]
        if iface_clean:
            commands.extend(
                [
                    f"interface {iface_clean}",
                    "switchport mode access",
                    f"switchport access vlan {vlan_id}",
                    "no shutdown",
                    "exit",
                ]
            )

        with self._connect() as conn:
            backup_path, hostname = self._save_backup_from_conn(conn, tag=f"pre_vlan_{vlan_id}")
            cli_output = conn.send_config_set(commands)
            conn.save_config()

            vlan_brief = conn.send_command("show vlan brief")
            vlans = parse_vlan_brief(vlan_brief)

        target = next((v for v in vlans if v["id"] == vlan_id), None)
        if not target or target["name"] != vlan_name or target["status"] != "active":
            msg = f"Validacao falhou para VLAN {vlan_id} ({vlan_name}). Estado atual: {target}"
            notify_event(
                "ERROR",
                "vlan_validacao",
                msg,
                details={"backup": str(backup_path)},
                webhook_url=self.config.webhook_url,
            )
            raise SwitchAutomationError(msg)

        assigned_ports = [p.strip() for p in target["ports"].split(",") if p.strip()]
        if iface_clean and iface_short not in assigned_ports and iface_clean not in assigned_ports:
            msg = (
                f"VLAN {vlan_id} criada, mas a porta {iface_clean} nao apareceu associada "
                f"em 'show vlan brief' ({target['ports']})."
            )
            notify_event("ERROR", "vlan_porta_validacao", msg, webhook_url=self.config.webhook_url)
            raise SwitchAutomationError(msg)

        msg = f"VLAN {vlan_id} ({vlan_name}) configurada e validada no switch {hostname}."
        if iface_clean:
            msg += f" Porta associada: {iface_clean}."

        notify_event(
            "INFO",
            "vlan_configurada",
            msg,
            details={"vlan_id": vlan_id, "name": vlan_name, "interface": iface_clean, "backup": str(backup_path)},
            webhook_url=self.config.webhook_url,
        )
        return {
            "vlan": target,
            "backup_path": str(backup_path),
            "cli_output": cli_output,
            "validated": True,
        }

    def remove_vlan(self, vlan_id: int) -> dict:
        ok_id, msg_id = validate_vlan_id(
            vlan_id,
            mgmt_vlan_id=self.config.mgmt_vlan_id,
            for_removal=True,
        )
        if not ok_id:
            notify_event("WARNING", "validacao_remocao_vlan", msg_id, webhook_url=self.config.webhook_url)
            raise SwitchAutomationError(msg_id)

        with self._connect() as conn:
            backup_path, hostname = self._save_backup_from_conn(conn, tag=f"pre_del_vlan_{vlan_id}")
            cli_output = conn.send_config_set([f"no vlan {vlan_id}"])
            conn.save_config()

            vlan_brief = conn.send_command("show vlan brief")
            vlans = parse_vlan_brief(vlan_brief)

        if any(v["id"] == vlan_id for v in vlans):
            msg = f"Validacao falhou: a VLAN {vlan_id} ainda consta no switch."
            notify_event("ERROR", "vlan_remocao_validacao", msg, webhook_url=self.config.webhook_url)
            raise SwitchAutomationError(msg)

        msg = f"VLAN {vlan_id} removida e validada no switch {hostname}."
        notify_event(
            "INFO",
            "vlan_removida",
            msg,
            details={"vlan_id": vlan_id, "backup": str(backup_path)},
            webhook_url=self.config.webhook_url,
        )
        return {
            "removed_vlan_id": vlan_id,
            "backup_path": str(backup_path),
            "cli_output": cli_output,
            "validated": True,
        }

    def send_backup_to_tftp_from_switch(
        self,
        tftp_server: str,
        remote_filename: str = "",
    ) -> dict:
        server = tftp_server.strip()
        if not server:
            raise SwitchAutomationError("Informe o IP ou hostname do servidor TFTP.")

        with self._connect() as conn:
            backup_path, hostname = self._save_backup_from_conn(conn, tag="tftp")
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
                extra = " (Dica: este IOS-XE bloqueia TFTP direto em modo seguro; use o modo 'Pela Aplicacao Python' ou habilite 'system mode insecure' no switch.)"
            msg = f"Falha ao enviar backup do switch para TFTP ({server}): {output.strip()}{extra}"
            notify_event(
                "ERROR",
                "backup_tftp_switch",
                msg,
                details={"server": server, "filename": filename},
                webhook_url=self.config.webhook_url,
            )
            raise SwitchAutomationError(msg)

        msg = f"Backup '{filename}' enviado direto do switch {hostname} para TFTP {server}."
        notify_event(
            "INFO",
            "backup_tftp_switch",
            msg,
            details={"server": server, "filename": filename, "local_backup": str(backup_path)},
            webhook_url=self.config.webhook_url,
        )
        return {
            "mode": "switch",
            "server": server,
            "filename": filename,
            "local_backup": str(backup_path),
            "cli_output": output,
        }

    def send_backup_file_to_tftp(
        self,
        backup_path: Path,
        tftp_server: str,
        tftp_port: int = 69,
        remote_filename: str = "",
    ) -> dict:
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
            )
            raise SwitchAutomationError(msg) from exc

        msg = f"Backup '{filename}' ({sent_bytes} bytes) enviado pela aplicacao para TFTP {server}:{tftp_port}."
        notify_event(
            "INFO",
            "backup_tftp_app",
            msg,
            details={"server": server, "port": tftp_port, "filename": filename, "bytes": sent_bytes},
            webhook_url=self.config.webhook_url,
        )
        return {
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
        state = self.get_state()
        divergences = check_compliance(
            current_state=state,
            expected_hostname=expected_hostname,
            expected_vlans=expected_vlans,
            mgmt_vlan_id=self.config.mgmt_vlan_id,
            check_unexpected_vlans=check_unexpected_vlans,
        )

        if divergences:
            notify_event(
                "WARNING",
                "validacao_conformidade",
                f"{len(divergences)} divergencia(s) detectada(s) no switch {state['hostname']}.",
                details={"divergences": divergences},
                webhook_url=self.config.webhook_url,
            )
        else:
            notify_event(
                "INFO",
                "validacao_conformidade",
                f"Switch {state['hostname']} em conformidade com a configuracao desejada.",
                webhook_url=self.config.webhook_url,
            )

        return {
            "compliant": len(divergences) == 0,
            "state": state,
            "divergences": divergences,
        }
