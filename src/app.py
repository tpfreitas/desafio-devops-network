import difflib
import sys
from pathlib import Path

import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.alerts import read_recent_events
from src.config import BACKUPS_DIR, SwitchConfig
from src.switch_client import CiscoSwitchClient, SwitchAutomationError
from src.validators import RESERVED_VLANS

st.set_page_config(page_title="Automacao Switch Cisco", layout="wide")


def get_client_from_sidebar() -> CiscoSwitchClient:
    defaults = SwitchConfig.from_env()
    with st.sidebar:
        st.header("Conexao com o Switch")
        host = st.text_input("IP / Host", value=defaults.host)
        port = st.number_input("Porta SSH", min_value=1, max_value=65535, value=defaults.port)
        username = st.text_input("Usuario SSH", value=defaults.username)
        password = st.text_input("Senha SSH", value=defaults.password, type="password")
        secret = st.text_input("Senha Enable", value=defaults.secret, type="password")
        mgmt_vlan = st.number_input(
            "VLAN de Gerencia (protegida)",
            min_value=1,
            max_value=4094,
            value=defaults.mgmt_vlan_id,
        )
        webhook_url = st.text_input(
            "Webhook de Alertas (opcional)",
            value=defaults.webhook_url,
            placeholder="https://discord.com/api/webhooks/...",
        )
        tftp_server = st.text_input(
            "Servidor TFTP padrao (opcional)",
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
        mgmt_vlan_id=int(mgmt_vlan),
        webhook_url=webhook_url.strip(),
        tftp_server=tftp_server.strip(),
        tftp_port=int(tftp_port),
    )
    return CiscoSwitchClient(cfg)


def refresh_state(client: CiscoSwitchClient) -> None:
    try:
        with st.spinner("Consultando estado atual do switch via SSH..."):
            st.session_state["switch_state"] = client.get_state()
            st.session_state["last_error"] = ""
    except SwitchAutomationError as exc:
        st.session_state["last_error"] = str(exc)


def main() -> None:
    st.title("Painel de Automacao - Switch Cisco (GNS3)")
    st.caption("Gerenciamento de VLANs e Hostname com backup automatico, validacao e alertas.")

    client = get_client_from_sidebar()

    with st.sidebar:
        if st.button("Conectar e Atualizar Dados", type="primary"):
            refresh_state(client)

    if "switch_state" not in st.session_state:
        st.info("Clique em 'Conectar e Atualizar Dados' na barra lateral para carregar o switch.")

    if st.session_state.get("last_error"):
        st.error(st.session_state["last_error"])

    state = st.session_state.get("switch_state")
    if state:
        col1, col2, col3 = st.columns(3)
        col1.metric("Hostname Atual", state["hostname"])
        col2.metric("Endereco SSH", f"{client.config.host}:{client.config.port}")
        col3.metric("Total de VLANs", len(state["vlans"]))

    tab_estado, tab_hostname, tab_vlans, tab_logs = st.tabs(
        ["Estado e Backups", "Alterar Hostname", "Gerenciar VLANs", "Alertas e Logs"]
    )

    with tab_estado:
        if state:
            st.subheader("VLANs configuradas no switch")
            st.dataframe(state["vlans"], hide_index=True)

            with st.expander("Saida bruta de 'show vlan brief'"):
                st.code(state["raw_vlan_brief"], language="text")
        else:
            st.write("Nenhum dado carregado ainda.")

        st.divider()
        st.subheader("Backup manual, envio TFTP e comparacao")
        if st.button("Gerar Backup Agora"):
            try:
                with st.spinner("Salvando running-config..."):
                    res = client.create_backup(tag="manual")
                st.success(f"Backup salvo com sucesso: {Path(res['backup_path']).name}")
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
                    "Metodo de envio",
                    [
                        "Pela Aplicacao Python (arquivo salvo em backups/)",
                        "Direto do Switch (copy running-config tftp:)",
                    ],
                    help="No Cisco IOS-XE em modo seguro, o comando TFTP direto no switch pode ser bloqueado; o modo Aplicacao Python envia o arquivo .cfg salvo via SSH.",
                )
                selected_for_tftp = st.selectbox(
                    "Arquivo local (usado no modo Aplicacao)",
                    names if names else ["(gere um backup local primeiro)"],
                )
                remote_name = st.text_input(
                    "Nome do arquivo no servidor TFTP (opcional)",
                    placeholder="Deixe vazio para usar o nome automatico",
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
            content = selected_path.read_text(encoding="utf-8")
            st.download_button(
                "Baixar backup selecionado",
                data=content,
                file_name=selected,
                mime="text/plain",
            )
            st.code(content, language="text")

            if len(names) >= 2:
                with st.expander("Comparar dois backups (diff)"):
                    c1, c2 = st.columns(2)
                    b_old = c1.selectbox("Backup anterior", names, index=1)
                    b_new = c2.selectbox("Backup recente", names, index=0)
                    diff_lines = list(
                        difflib.unified_diff(
                            (BACKUPS_DIR / b_old).read_text(encoding="utf-8").splitlines(),
                            (BACKUPS_DIR / b_new).read_text(encoding="utf-8").splitlines(),
                            fromfile=b_old,
                            tofile=b_new,
                            lineterm="",
                        )
                    )
                    if diff_lines:
                        st.code("\n".join(diff_lines), language="diff")
                    else:
                        st.info("Os dois backups selecionados possuem configuracoes identicas.")

    with tab_hostname:
        st.subheader("Alterar Hostname do Switch")
        current_host = state["hostname"] if state else ""
        with st.form("form_hostname"):
            new_hostname = st.text_input(
                "Novo Hostname",
                value=current_host,
                placeholder="Ex: SW-CORE-LAB01",
            )
            submitted = st.form_submit_button("Aplicar Hostname (com Backup e Validacao)")

        if submitted:
            try:
                with st.spinner("Fazendo backup, aplicando hostname e validando..."):
                    res = client.configure_hostname(new_hostname)
                st.success(
                    f"Hostname alterado de '{res['old_hostname']}' para '{res['new_hostname']}' "
                    f"e validado no switch."
                )
                st.caption(f"Backup pre-alteracao: {Path(res['backup_path']).name}")
                refresh_state(client)
            except SwitchAutomationError as exc:
                st.error(str(exc))

    with tab_vlans:
        col_add, col_del = st.columns(2)

        with col_add:
            st.subheader("Criar ou Atualizar VLAN")
            available_ifaces = [""]
            if state:
                available_ifaces.extend(
                    [i for i in state["interfaces"] if i.lower() not in {"et0/0", "ethernet0/0"}]
                )

            with st.form("form_vlan_add"):
                vlan_id = st.number_input("ID da VLAN (2 a 4094)", min_value=2, max_value=4094, value=10)
                vlan_name = st.text_input("Nome da VLAN", placeholder="Ex: DADOS_TI")
                iface = st.selectbox(
                    "Associar porta em modo access (opcional)",
                    available_ifaces,
                )
                sub_add = st.form_submit_button("Aplicar VLAN")

            if sub_add:
                try:
                    with st.spinner("Fazendo backup, criando VLAN e validando..."):
                        res = client.configure_vlan(int(vlan_id), vlan_name, interface=iface)
                    st.success(
                        f"VLAN {res['vlan']['id']} ({res['vlan']['name']}) validada com status "
                        f"'{res['vlan']['status']}'."
                    )
                    st.caption(f"Backup pre-alteracao: {Path(res['backup_path']).name}")
                    refresh_state(client)
                except SwitchAutomationError as exc:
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
                try:
                    with st.spinner("Fazendo backup, removendo VLAN e validando..."):
                        res = client.remove_vlan(int(del_id))
                    st.success(f"VLAN {res['removed_vlan_id']} removida e validada.")
                    st.caption(f"Backup pre-alteracao: {Path(res['backup_path']).name}")
                    refresh_state(client)
                except SwitchAutomationError as exc:
                    st.error(str(exc))

    with tab_logs:
        st.subheader("Historico de Alertas e Auditoria")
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
