from datetime import datetime
import difflib
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path

import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.alerts import read_recent_events
from src.config import BACKUPS_DIR, BASE_DIR, SwitchConfig
from src.switch_client import CiscoSwitchClient, SwitchAutomationError
from src.validators import (
    RESERVED_VLANS,
    load_desired_config_file,
    sanitize_config_text,
    short_interface_name,
    validate_desired_config_data,
)

DESIRED_CONFIG_PATH = Path(
    os.getenv("DESIRED_CONFIG_PATH", str(BASE_DIR / "desired_config.json"))
)

st.set_page_config(page_title="Automação Switch Cisco", layout="wide")


def get_client_from_sidebar() -> CiscoSwitchClient:
    defaults = SwitchConfig.from_env()
    with st.sidebar:
        st.header("Conexão com o Switch")
        host = st.text_input("IP / Host", value=defaults.host)
        port = st.number_input("Porta SSH", min_value=1, max_value=65535, value=defaults.port)
        username = st.text_input("Usuário SSH", value=defaults.username)
        password = st.text_input("Senha SSH", value=defaults.password, type="password")
        secret = st.text_input("Senha Enable", value=defaults.secret, type="password")
        st.number_input(
            "VLAN de Gerência (protegida)",
            min_value=1,
            max_value=4094,
            value=defaults.mgmt_vlan_id,
            disabled=True,
            help="Definida no inventário (.env: MGMT_VLAN_ID) para impedir alteração ou remoção acidental.",
        )
        webhook_url = st.text_input(
            "Webhook de Alertas (opcional)",
            value=defaults.webhook_url,
            type="password",
            placeholder="https://discord.com/api/webhooks/...",
        )
        tftp_server = st.text_input(
            "Servidor TFTP padrão (opcional)",
            value=defaults.tftp_server,
            placeholder="Ex: 10.77.77.1 ou 192.168.1.10",
        )
        tftp_port = st.number_input("Porta TFTP", min_value=1, max_value=65535, value=defaults.tftp_port)

    cfg = SwitchConfig(
        host=host.strip(),
        port=int(port),
        username=username.strip(),
        password=password,
        secret=secret,
        mgmt_vlan_id=defaults.mgmt_vlan_id,
        webhook_url=webhook_url.strip(),
        tftp_server=tftp_server.strip(),
        tftp_port=int(tftp_port),
        ssh_strict=defaults.ssh_strict,
        ssh_known_hosts=defaults.ssh_known_hosts,
    )
    return CiscoSwitchClient(cfg)


def invalidate_cached_results() -> None:
    st.session_state.pop("switch_state", None)
    st.session_state.pop("last_compliance", None)


def refresh_state(client: CiscoSwitchClient) -> bool:
    try:
        with st.spinner("Consultando estado atual do switch via SSH..."):
            state = client.get_state()
        st.session_state["switch_state"] = state
        st.session_state["state_target"] = client.target_label
        st.session_state["last_error"] = ""
        return True
    except SwitchAutomationError as exc:
        invalidate_cached_results()
        st.session_state["last_error"] = str(exc)
        return False


def format_timestamp_local(iso_ts: str | None) -> str:
    """Formata timestamp ISO-8601 no fuso horário local de forma legível."""
    if not iso_ts or iso_ts == "-":
        return "-"
    try:
        dt = datetime.fromisoformat(str(iso_ts).strip())
    except (TypeError, ValueError):
        return str(iso_ts)
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%d/%m %H:%M:%S")


def _desired_file_sha256(path: Path) -> str:
    """Calcula SHA-256 do arquivo de configuração desejada para detectar edições externas."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _coerce_editor_vlans(edited_vlans: object) -> list[dict]:
    """Normaliza o retorno do st.data_editor (lista de dicts ou DataFrame) para lista de dicts."""
    if edited_vlans is None:
        return []
    to_dict = getattr(edited_vlans, "to_dict", None)
    if callable(to_dict):
        return list(to_dict("records"))
    if isinstance(edited_vlans, list):
        return [dict(item) for item in edited_vlans if isinstance(item, dict)]
    return []


def check_compliance_staleness(
    comp: dict | None,
    current_hostname: str,
    current_vlans: object,
    current_check_extra: bool,
    current_target: str,
    current_desired_sha256: str,
    mgmt_vlan_id: int = 99,
) -> str:
    """Retorna motivo caso o resultado de conformidade anterior tenha ficado desatualizado."""
    if not comp:
        return ""

    if comp.get("checked_target") and comp.get("checked_target") != current_target:
        return f"o equipamento de destino mudou para '{current_target}'"

    if bool(comp.get("check_unexpected_vlans")) != bool(current_check_extra):
        return "a opção de verificar VLANs extras foi alterada"

    if comp.get("desired_file_sha256", "") != current_desired_sha256:
        return f"o arquivo {DESIRED_CONFIG_PATH.name} foi alterado"

    baseline = comp.get("validated_payload")
    if not isinstance(baseline, dict):
        return "o padrão de comparação anterior não está disponível"

    try:
        current_payload = validate_desired_config_data(
            {"hostname": current_hostname, "vlans": _coerce_editor_vlans(current_vlans)},
            mgmt_vlan_id=mgmt_vlan_id,
        )
    except ValueError:
        return "os parâmetros esperados foram editados e divergem da última verificação"

    if current_payload.get("hostname") != baseline.get("hostname"):
        return "o hostname esperado foi alterado"

    if current_payload.get("vlans") != baseline.get("vlans"):
        return "a lista de VLANs ou portas esperadas foi alterada"

    return ""


def _render_stage_summary(res: dict) -> None:
    stages = res.get("stages") or {}
    persistence_status = res.get("persistence_status", "")
    persisted = bool(stages.get("persisted", res.get("persisted", False)))
    saved_startup = bool(stages.get("saved_startup", res.get("saved_startup", False)))

    if not res.get("changed", True):
        if persistence_status == "divergente":
            st.warning(
                "Estado ativo conforme, porém há divergência entre a configuração ativa e o startup-config salvo."
            )
        elif persisted and persistence_status == "confirmada":
            st.info(
                "Idempotência: estado operacional conforme e persistência confirmada; nenhuma escrita foi necessária."
            )
        else:
            st.info(
                "Estado operacional conforme; nenhuma escrita foi executada (persistência não integralmente comprovada)."
            )
        if res.get("persistence_note"):
            st.caption(res["persistence_note"])
        return

    parts = []
    if stages.get("backup_created"):
        parts.append("Backup gerado")
    if stages.get("applied"):
        parts.append("Aplicado via CLI")
    if stages.get("validated_running"):
        parts.append("Validado no estado ativo")
    if saved_startup and persisted:
        parts.append("Gravado e persistência confirmada")
    elif saved_startup:
        parts.append("Gravado em NVRAM (persistência parcial/não comprovada)")
    if parts:
        st.caption("Etapas concluídas: " + " → ".join(parts))

    if persistence_status == "divergente":
        st.warning("Configuração ativa aplicada, porém o startup-config ainda diverge do estado esperado.")
    elif persistence_status == "parcial_startup_confirmado_vlan_dat_nao_verificado" or (
        saved_startup and not persisted
    ):
        st.info(
            "Gravação em NVRAM executada; a persistência integral do banco de VLANs (vlan.dat) requer verificação específica."
        )

    if res.get("backup_path"):
        st.caption(f"Backup pré-alteração: `{Path(res['backup_path']).name}`")
    if res.get("persistence_note"):
        st.caption(res["persistence_note"])


def main() -> None:
    st.title("Painel de Automação — Switch Cisco (GNS3)")
    st.caption("Gerenciamento de VLANs e Hostname com backup automático, validação, persistência e alertas.")

    client = get_client_from_sidebar()

    prev_target = st.session_state.get("state_target")
    if prev_target and prev_target != client.target_label:
        invalidate_cached_results()
        st.session_state["state_target"] = client.target_label

    with st.sidebar:
        if st.button("Conectar e Atualizar Dados", type="primary"):
            st.session_state.pop("last_compliance", None)
            refresh_state(client)

    if "switch_state" not in st.session_state and not st.session_state.get("last_error"):
        st.info("Clique em 'Conectar e Atualizar Dados' na barra lateral para consultar o switch.")

    if st.session_state.get("last_error"):
        st.error(st.session_state["last_error"])

    state = st.session_state.get("switch_state")
    if state:
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Hostname Atual", state["hostname"])
        col2.metric("Equipamento", state.get("target", client.target_label))
        col3.metric("Total de VLANs", len(state["vlans"]))
        col4.metric("Última Consulta", format_timestamp_local(state.get("queried_at")))

    tab_estado, tab_hostname, tab_vlans, tab_conformidade, tab_logs = st.tabs(
        ["Estado e Backups", "Alterar Hostname", "Gerenciar VLANs", "Validar Conformidade", "Alertas e Logs"]
    )

    with tab_estado:
        if state:
            st.subheader("VLANs configuradas no switch")
            st.caption(f"Origem: `{state.get('target', client.target_label)}` | Consultado em: `{state.get('queried_at', '-')}`")
            st.dataframe(state["vlans"], hide_index=True)

            with st.expander("Saída bruta de 'show vlan brief'"):
                st.code(state["raw_vlan_brief"], language="text")
        else:
            st.write("Nenhum dado ativo carregado no momento.")

        st.divider()
        st.subheader("Backup manual, envio TFTP e comparação")
        if st.button("Gerar Backup Agora"):
            try:
                with st.spinner("Salvando running-config e manifesto das VLANs..."):
                    res = client.create_backup(tag="manual")
                st.success(
                    f"Backup salvo com sucesso: {Path(res['backup_path']).name} "
                    f"(manifesto: {Path(res['manifest_path']).name})"
                )
            except SwitchAutomationError as exc:
                st.error(str(exc))

        backup_files = sorted(BACKUPS_DIR.glob("*.cfg"), reverse=True)
        names = [p.name for p in backup_files]

        with st.expander("Enviar backup para servidor TFTP"):
            with st.form("form_tftp_backup"):
                tftp_ip = st.text_input(
                    "IP do servidor TFTP",
                    value=client.config.tftp_server,
                    placeholder="Ex: 10.77.77.1",
                )
                tftp_mode = st.radio(
                    "Método de envio",
                    [
                        "Pela Aplicação Python (arquivo salvo em backups/)",
                        "Direto do Switch (copy running-config tftp:)",
                    ],
                    help="No Cisco IOS-XE em modo seguro, o comando TFTP direto no switch pode ser bloqueado; o modo Aplicação Python envia o arquivo .cfg salvo via SSH.",
                )
                selected_for_tftp = st.selectbox(
                    "Arquivo local (usado no modo Aplicação)",
                    names if names else ["(gere um backup local primeiro)"],
                )
                remote_name = st.text_input(
                    "Nome do arquivo no servidor TFTP (opcional)",
                    placeholder="Deixe vazio para usar o nome automático",
                )
                sub_tftp = st.form_submit_button("Enviar Backup para TFTP")

            if sub_tftp:
                try:
                    if tftp_mode.startswith("Direto do Switch"):
                        with st.spinner("Executando copy running-config tftp no switch..."):
                            res_tftp = client.send_backup_to_tftp_from_switch(
                                tftp_server=tftp_ip,
                                remote_filename=remote_name,
                            )
                        st.success(
                            f"Backup '{res_tftp['filename']}' enviado direto do switch para TFTP {res_tftp['server']}."
                        )
                    else:
                        if not names:
                            st.warning("Nenhum backup local encontrado. Clique em 'Gerar Backup Agora' antes.")
                        else:
                            with st.spinner("Enviando arquivo via TFTP..."):
                                res_tftp = client.send_backup_file_to_tftp(
                                    backup_path=BACKUPS_DIR / selected_for_tftp,
                                    tftp_server=tftp_ip,
                                    tftp_port=client.config.tftp_port,
                                    remote_filename=remote_name,
                                )
                            st.success(
                                f"Backup '{res_tftp['filename']}' ({res_tftp['bytes']} bytes) enviado para TFTP "
                                f"{res_tftp['server']}:{res_tftp['port']}."
                            )
                except SwitchAutomationError as exc:
                    st.error(str(exc))

        if backup_files:
            selected = st.selectbox("Visualizar arquivo de backup", names)
            selected_path = BACKUPS_DIR / selected
            raw_content = selected_path.read_text(encoding="utf-8")
            sanitized_content = sanitize_config_text(raw_content)

            show_raw = st.checkbox(
                "Exibir conteúdo bruto sem mascarar segredos (uso restrito ao laboratório)",
                value=False,
            )
            displayed_content = raw_content if show_raw else sanitized_content

            st.download_button(
                "Baixar backup selecionado (sanitizado)" if not show_raw else "Baixar backup bruto selecionado",
                data=displayed_content,
                file_name=selected,
                mime="text/plain",
            )
            st.code(displayed_content, language="text")

            manifest_candidate = selected_path.with_suffix(".manifest.json")
            if manifest_candidate.is_file():
                with st.expander("Manifesto complementar (hash SHA-256 e snapshot de VLANs)"):
                    st.code(manifest_candidate.read_text(encoding="utf-8"), language="json")

            if len(names) >= 2:
                with st.expander("Comparar dois backups (diff)"):
                    c1, c2 = st.columns(2)
                    b_old = c1.selectbox("Backup anterior", names, index=1)
                    b_new = c2.selectbox("Backup recente", names, index=0)
                    old_lines = sanitize_config_text(
                        (BACKUPS_DIR / b_old).read_text(encoding="utf-8")
                    ).splitlines()
                    new_lines = sanitize_config_text(
                        (BACKUPS_DIR / b_new).read_text(encoding="utf-8")
                    ).splitlines()
                    diff_lines = list(
                        difflib.unified_diff(
                            old_lines,
                            new_lines,
                            fromfile=b_old,
                            tofile=b_new,
                            lineterm="",
                        )
                    )
                    if diff_lines:
                        st.code("\n".join(diff_lines), language="diff")
                    else:
                        st.info("Os dois backups selecionados possuem configurações idênticas.")

    with tab_hostname:
        st.subheader("Alterar Hostname do Switch")
        current_host = state["hostname"] if state else ""
        with st.form("form_hostname"):
            new_hostname = st.text_input(
                "Novo Hostname",
                value=current_host,
                placeholder="Ex: SWITCH_AUTOMACAO",
            )
            submitted = st.form_submit_button("Aplicar Hostname (com Backup, Validação e Persistência)")

        if submitted:
            st.session_state.pop("last_compliance", None)
            try:
                with st.spinner("Validando, salvando backup, aplicando hostname e confirmando persistência..."):
                    res = client.configure_hostname(new_hostname)
                if res.get("changed"):
                    st.success(
                        f"Hostname alterado de '{res['old_hostname']}' para '{res['new_hostname']}', "
                        "validado em running-config e confirmado em startup-config."
                    )
                _render_stage_summary(res)
                refresh_state(client)
            except SwitchAutomationError as exc:
                st.session_state["last_error"] = str(exc)
                st.error(str(exc))

    with tab_vlans:
        col_add, col_del = st.columns(2)

        with col_add:
            st.subheader("Criar ou Atualizar VLAN")
            available_ifaces = [""]
            if state:
                available_ifaces.extend(
                    [
                        i
                        for i in state["interfaces"]
                        if short_interface_name(i).lower() != "et0/0"
                    ]
                )

            with st.form("form_vlan_add"):
                vlan_id = st.number_input("ID da VLAN (2 a 4094)", min_value=2, max_value=4094, value=10)
                vlan_name = st.text_input("Nome da VLAN", placeholder="Ex: VLAN_DADOS ou VLAN_SEGURANÇA")
                iface = st.selectbox(
                    "Associar porta em modo access (opcional)",
                    available_ifaces,
                )
                sub_add = st.form_submit_button("Aplicar VLAN")

            if sub_add:
                st.session_state.pop("last_compliance", None)
                try:
                    with st.spinner("Validando, salvando backup, aplicando VLAN e confirmando persistência..."):
                        res = client.configure_vlan(int(vlan_id), vlan_name, interface=iface)
                    if res.get("changed"):
                        st.success(
                            f"VLAN {res['vlan']['id']} ({res['vlan']['name']}) validada no estado ativo "
                            f"(status '{res['vlan']['status']}') e gravada em NVRAM."
                        )
                    _render_stage_summary(res)
                    refresh_state(client)
                except SwitchAutomationError as exc:
                    st.session_state["last_error"] = str(exc)
                    st.error(str(exc))

        with col_del:
            st.subheader("Remover VLAN")
            removable_ids = []
            if state:
                removable_ids = [
                    v["id"]
                    for v in state["vlans"]
                    if v["id"] not in RESERVED_VLANS and v["id"] != client.config.mgmt_vlan_id
                ]

            with st.form("form_vlan_del"):
                if removable_ids:
                    del_id = st.selectbox("Selecione a VLAN para remover", removable_ids)
                else:
                    del_id = st.number_input("ID da VLAN para remover", min_value=2, max_value=4094, value=10)
                sub_del = st.form_submit_button("Remover VLAN")

            if sub_del:
                st.session_state.pop("last_compliance", None)
                try:
                    with st.spinner("Validando, salvando backup, removendo VLAN e gravando..."):
                        res = client.remove_vlan(int(del_id))
                    if res.get("changed"):
                        st.success(
                            f"VLAN {res['removed_vlan_id']} removida, validada como ausente e gravada em NVRAM."
                        )
                    _render_stage_summary(res)
                    refresh_state(client)
                except SwitchAutomationError as exc:
                    st.session_state["last_error"] = str(exc)
                    st.error(str(exc))

    with tab_conformidade:
        st.subheader("Validação de Configuração (Desejada vs. Switch Atual)")
        st.caption(
            "Compara o hostname e as VLANs atuais do switch com o padrão definido em desired_config.json."
        )

        desired_error = ""
        try:
            desired = load_desired_config_file(DESIRED_CONFIG_PATH, mgmt_vlan_id=client.config.mgmt_vlan_id)
        except ValueError as exc:
            desired_error = str(exc)
            desired = {"hostname": "", "vlans": []}

        if desired_error:
            st.error(f"Erro no arquivo de padrão desejado ({DESIRED_CONFIG_PATH.name}): {desired_error}")

        exp_hostname = st.text_input(
            "Hostname esperado",
            value=desired.get("hostname", ""),
            key="compliance_hostname",
        )
        st.write("VLANs esperadas no padrão:")
        edited_vlans = st.data_editor(
            desired.get("vlans", []),
            num_rows="dynamic",
            hide_index=True,
            column_config={
                "id": st.column_config.NumberColumn("ID VLAN", min_value=2, max_value=4094, step=1, required=True),
                "name": st.column_config.TextColumn("Nome Esperado", max_chars=32, required=True),
                "ports": st.column_config.TextColumn("Portas (opcional, ex: Et0/1)"),
            },
            key="compliance_vlans_editor",
        )
        check_extra = st.checkbox(
            "Alertar se existirem VLANs extras fora do padrão no switch",
            value=True,
            key="compliance_check_extra",
        )

        c_save, c_check = st.columns(2)
        if c_save.button("Salvar Padrão Desejado"):
            tmp_path = None
            try:
                validated_payload = validate_desired_config_data(
                    {"hostname": exp_hostname, "vlans": _coerce_editor_vlans(edited_vlans)},
                    mgmt_vlan_id=client.config.mgmt_vlan_id,
                )
                tmp_path = DESIRED_CONFIG_PATH.with_name(
                    f".{DESIRED_CONFIG_PATH.name}.{uuid.uuid4().hex[:8]}.tmp"
                )
                tmp_path.write_text(
                    json.dumps(validated_payload, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
                tmp_path.replace(DESIRED_CONFIG_PATH)
                tmp_path = None
                st.session_state.pop("last_compliance", None)
                st.success(f"Padrão validado e salvo em {DESIRED_CONFIG_PATH.name}.")
            except (ValueError, OSError) as exc:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                st.error(f"Não foi possível salvar o padrão: {exc}")

        current_desired_sha = _desired_file_sha256(DESIRED_CONFIG_PATH)

        if c_check.button("Verificar Divergências no Switch", type="primary"):
            try:
                validated_payload = validate_desired_config_data(
                    {"hostname": exp_hostname, "vlans": _coerce_editor_vlans(edited_vlans)},
                    mgmt_vlan_id=client.config.mgmt_vlan_id,
                )
                with st.spinner("Comparando configuração atual do switch com o padrão desejado..."):
                    comp = client.validate_compliance(
                        expected_hostname=validated_payload["hostname"],
                        expected_vlans=validated_payload["vlans"],
                        check_unexpected_vlans=check_extra,
                    )
                comp["checked_target"] = client.target_label
                comp["check_unexpected_vlans"] = bool(check_extra)
                comp["desired_file_sha256"] = current_desired_sha
                comp["validated_payload"] = validated_payload
                st.session_state["switch_state"] = comp["state"]
                st.session_state["state_target"] = client.target_label
                st.session_state["last_compliance"] = comp
                st.session_state["last_error"] = ""
            except (ValueError, SwitchAutomationError) as exc:
                invalidate_cached_results()
                st.session_state["last_error"] = str(exc)
                st.error(str(exc))

        comp = st.session_state.get("last_compliance")
        stale_reason = check_compliance_staleness(
            comp=comp,
            current_hostname=exp_hostname,
            current_vlans=edited_vlans,
            current_check_extra=check_extra,
            current_target=client.target_label,
            current_desired_sha256=current_desired_sha,
            mgmt_vlan_id=client.config.mgmt_vlan_id,
        )
        if stale_reason:
            st.session_state.pop("last_compliance", None)
            comp = None
            st.info(
                f"Resultado de conformidade anterior invalidado ({stale_reason}). "
                "Clique em 'Verificar Divergências no Switch' para revalidar."
            )

        if comp:
            st.caption(
                f"Equipamento: `{comp['state'].get('target', client.target_label)}` | "
                f"Verificado em: `{format_timestamp_local(comp.get('checked_at'))}` | "
                f"Padrão: `{comp.get('expected_hostname')}` ({len(comp.get('expected_vlans', []))} VLANs)"
            )
            if comp["compliant"]:
                st.success(
                    f"Configuração em conformidade! O switch '{comp['state']['hostname']}' corresponde ao padrão desejado."
                )
            else:
                divs = comp["divergences"]
                st.error(
                    f"ALERTA DE DIVERGÊNCIA: {len(divs)} configuração(ões) fora do padrão encontrada(s) no switch!"
                )
                for d in divs:
                    st.warning(
                        f"**{d['item']}** — Esperado: `{d['esperado']}` | Encontrado: `{d['encontrado']}` ({d['detalhe']})"
                    )
                st.dataframe(divs, hide_index=True)

    with tab_logs:
        st.subheader("Histórico de Alertas e Auditoria")
        events = read_recent_events(limit=50)
        if not events:
            st.info("Nenhum evento registrado ainda.")
        else:
            severity = st.multiselect(
                "Filtrar por severidade",
                ["INFO", "WARNING", "ERROR"],
                default=["INFO", "WARNING", "ERROR"],
            )
            filtered = [e for e in events if e.get("level") in severity]
            st.dataframe(filtered, hide_index=True)


if __name__ == "__main__":
    main()
