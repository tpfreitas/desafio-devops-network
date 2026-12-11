import json
from pathlib import Path
import pytest

from src import alerts, switch_client
from src.config import SwitchConfig
from src.switch_client import CiscoSwitchClient, SwitchAutomationError


VLAN_TABLE_BASE = """
VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
1    default                          active    Et0/1, Et0/2, Et0/3
99   GERENCIA                         active    Et0/0
"""

INT_BRIEF_BASE = """
Interface              IP-Address      OK? Method Status                Protocol
Ethernet0/0            unassigned      YES unset  up                    up
Ethernet0/1            unassigned      YES unset  up                    up
Ethernet0/2            unassigned      YES unset  up                    up
Ethernet0/3            unassigned      YES unset  up                    up
"""


class FakeNetmikoConn:
    def __init__(self, responses=None, save_return="[OK]", config_return="", startup_hostname="SWITCH_AUTOMACAO"):
        self.responses = dict(responses or {})
        self.save_return = save_return
        self.config_return = config_return
        self.startup_hostname = startup_hostname
        self.calls = []
        self.config_batches = []
        self.save_called = 0
        self.disconnected = False

    def enable(self):
        return ""

    def set_base_prompt(self):
        return ""

    def send_command(self, cmd, **kwargs):
        self.calls.append(cmd)
        val = self.responses.get(cmd)
        if callable(val):
            return val()
        if val is not None:
            return val
        if cmd == "show startup-config | include ^hostname":
            return f"hostname {self.startup_hostname}"
        return ""

    def send_config_set(self, commands, **kwargs):
        self.config_batches.append(list(commands))
        if callable(self.config_return):
            return self.config_return(commands)
        return self.config_return

    def save_config(self):
        self.save_called += 1
        if callable(self.save_return):
            return self.save_return()
        return self.save_return

    def disconnect(self):
        self.disconnected = True


@pytest.fixture
def isolated_client(tmp_path, monkeypatch):
    backups_dir = tmp_path / "backups"
    backups_dir.mkdir()
    events_file = tmp_path / "eventos.jsonl"
    monkeypatch.setattr(switch_client, "BACKUPS_DIR", backups_dir)
    monkeypatch.setattr(alerts, "EVENTS_FILE", events_file)

    cfg = SwitchConfig(
        host="192.0.2.10",
        port=2222,
        username="admin",
        password="lab-password",
        secret="lab-secret",
    )
    return CiscoSwitchClient(cfg), backups_dir, events_file


def test_config_exige_credenciais_e_desabilita_chaves_ssh():
    empty_cfg = SwitchConfig(host="192.0.2.10", port=2222, username="admin", password="", secret="")
    with pytest.raises(ValueError, match="Senha SSH"):
        empty_cfg.to_netmiko_params()

    ok_cfg = SwitchConfig(host="192.0.2.10", port=2222, username="admin", password="abc", secret="")
    params = ok_cfg.to_netmiko_params()
    assert params["allow_agent"] is False
    assert params["use_keys"] is False
    assert params["encoding"] == "utf-8"


def test_backup_rejeita_saida_vazia_e_gera_manifesto(isolated_client, monkeypatch):
    client, backups_dir, _ = isolated_client

    conn_empty = FakeNetmikoConn(responses={"show running-config": "   ", "show vlan brief": VLAN_TABLE_BASE})
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_empty)
    with pytest.raises(SwitchAutomationError, match="vazia"):
        client.create_backup(tag="teste")
    assert list(backups_dir.glob("*.cfg")) == []

    running_ok = "!\nhostname SWITCH_AUTOMACAO\n!\ninterface Et0/0\n!\nend\n"
    conn_ok = FakeNetmikoConn(responses={"show running-config": running_ok, "show vlan brief": VLAN_TABLE_BASE})
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_ok)
    res = client.create_backup(tag="teste")
    cfg_path = Path(res["backup_path"])
    manifest_path = Path(res["manifest_path"])
    assert cfg_path.is_file()
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["hostname"] == "SWITCH_AUTOMACAO"
    assert len(manifest["sha256"]) == 64
    assert any(v["id"] == 99 for v in manifest["vlans"])


def test_hostname_valida_antes_de_salvar_e_rejeita_erro_save(isolated_client, monkeypatch):
    client, _, _ = isolated_client
    running_ok = "!\nhostname OLD_SW\n!\nend\n"

    # 1. Validacao em running-config falha -> save_config NAO pode ser chamado
    conn_bad_run = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname OLD_SW",
            "show vlan brief": VLAN_TABLE_BASE,
            "show ip interface brief": INT_BRIEF_BASE,
            "show running-config": running_ok,
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_bad_run)
    with pytest.raises(SwitchAutomationError, match="antes da gravação"):
        client.configure_hostname("SWITCH_AUTOMACAO")
    assert conn_bad_run.save_called == 0

    # 2. running-config bate, mas save_config retorna erro textual -> falha em persistence
    state = {"host": "OLD_SW"}

    def run_host():
        return f"hostname {state['host']}"

    def on_cfg(cmds):
        state["host"] = "SWITCH_AUTOMACAO"
        return ""

    conn_bad_save = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": run_host,
            "show vlan brief": VLAN_TABLE_BASE,
            "show ip interface brief": INT_BRIEF_BASE,
            "show running-config": running_ok,
        },
        config_return=on_cfg,
        save_return="%Error: NVRAM full",
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_bad_save)
    with pytest.raises(SwitchAutomationError, match="rejeitada") as exc_info:
        client.configure_hostname("SWITCH_AUTOMACAO")
    assert exc_info.value.stage == "persistence"


def test_hostname_confirma_startup_e_idempotencia(isolated_client, monkeypatch):
    client, _, _ = isolated_client

    conn_idemp = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show startup-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": VLAN_TABLE_BASE,
            "show ip interface brief": INT_BRIEF_BASE,
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_idemp)
    res = client.configure_hostname("SWITCH_AUTOMACAO")
    assert res["changed"] is False
    assert res["persisted"] is True
    assert conn_idemp.config_batches == []
    assert conn_idemp.save_called == 0

    # Se startup diverge, deve falhar na checagem de persistencia
    state = {"host": "OLD_SW"}
    conn_bad_startup = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": lambda: f"hostname {state['host']}",
            "show startup-config | include ^hostname": "hostname OLD_SW",
            "show vlan brief": VLAN_TABLE_BASE,
            "show ip interface brief": INT_BRIEF_BASE,
            "show running-config": "!\nhostname OLD_SW\n!\nend\n",
        },
        config_return=lambda cmds: state.__setitem__("host", "SWITCH_AUTOMACAO") or "",
        save_return="[OK]",
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_bad_startup)
    with pytest.raises(SwitchAutomationError, match="startup-config"):
        client.configure_hostname("SWITCH_AUTOMACAO")


def test_vlan_cedilha_idempotencia_diff_e_protecao_gerencia(isolated_client, monkeypatch):
    client, _, _ = isolated_client

    vlan_with_50 = """
VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
1    default                          active    Et0/1, Et0/2
50   VLAN_SEGURANÇA                   active    Et0/3
99   GERENCIA                         active    Et0/0
"""
    conn_idemp = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": vlan_with_50,
            "show ip interface brief": INT_BRIEF_BASE,
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_idemp)
    res_same = client.configure_vlan(50, "VLAN_SEGURANÇA", interface="Ethernet0/3")
    assert res_same["changed"] is False
    assert conn_idemp.config_batches == []
    assert conn_idemp.save_called == 0

    # Interface desconhecida bloqueada
    with pytest.raises(SwitchAutomationError, match="não encontrada"):
        client.configure_vlan(50, "VLAN_SEGURANÇA", interface="Et9/9")

    # Interface Et0/0 protegida contra outra VLAN
    with pytest.raises(SwitchAutomationError, match="gerência"):
        client.configure_vlan(50, "VLAN_SEGURANÇA", interface="Ethernet0/0")

    # Se VLAN 50 ja existe mas falta porta Et0/2, aplica APENAS comandos de interface (diff)
    vlan_no_et02 = """
VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
1    default                          active    Et0/1, Et0/2
50   VLAN_SEGURANÇA                   active    Et0/3
99   GERENCIA                         active    Et0/0
"""
    vlan_after = """
VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
1    default                          active    Et0/1
50   VLAN_SEGURANÇA                   active    Et0/2, Et0/3
99   GERENCIA                         active    Et0/0
"""
    applied = {"done": False}
    conn_diff = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": lambda: vlan_after if applied["done"] else vlan_no_et02,
            "show ip interface brief": INT_BRIEF_BASE,
            "show running-config": "!\nhostname SWITCH_AUTOMACAO\n!\nend\n",
            "show startup-config | section interface Ethernet0/2": "interface Ethernet0/2\n switchport access vlan 50",
        },
        config_return=lambda cmds: applied.__setitem__("done", True) or "",
        save_return="[OK]",
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_diff)
    res_diff = client.configure_vlan(50, "VLAN_SEGURANÇA", interface="Et0/2")
    assert res_diff["changed"] is True
    assert len(conn_diff.config_batches) == 1
    assert conn_diff.config_batches[0][0] == "interface Ethernet0/2"
    assert "vlan 50" not in conn_diff.config_batches[0]


def test_remocao_vlan_rejeita_leitura_vazia_e_falha_parcial(isolated_client, monkeypatch):
    client, _, _ = isolated_client

    conn_empty_vlan = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": "",
            "show ip interface brief": INT_BRIEF_BASE,
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_empty_vlan)
    with pytest.raises(SwitchAutomationError, match="vazia"):
        client.remove_vlan(50)

    # Perda de sessao durante send_config_set deve informar estagio parcial
    conn_drop = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": "VLAN Name Status Ports\n---- ---- ---- ----\n1 default active Et0/1\n50 VLAN_SEGURANÇA active Et0/3\n99 GERENCIA active Et0/0\n",
            "show ip interface brief": INT_BRIEF_BASE,
            "show running-config": "!\nhostname SWITCH_AUTOMACAO\n!\nend\n",
        },
        config_return=lambda cmds: (_ for _ in ()).throw(EOFError("Conexao encerrada")),
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_drop)
    with pytest.raises(SwitchAutomationError, match="Falha parcial") as exc_info:
        client.remove_vlan(50)
    assert exc_info.value.stages["backup_created"] is True
    assert exc_info.value.stages["saved_startup"] is False


def test_r01_integridade_manifesto_e_backup_publicado(tmp_path):
    from src.config import BASE_DIR
    from src.validators import verify_backup_manifest_pair

    backups_dir = BASE_DIR / "backups"
    cfg_path = backups_dir / "evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.cfg"
    manifest_path = backups_dir / "evidencia_04_SWITCH_AUTOMACAO_pos_homologacao.manifest.json"
    assert cfg_path.is_file()
    assert manifest_path.is_file()

    ok, detail = verify_backup_manifest_pair(cfg_path, manifest_path)
    assert ok is True, detail

    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest_data.get("sanitized") is True
    assert manifest_data["size_bytes"] == len(cfg_path.read_bytes())

    # Qualquer divergencia no arquivo .cfg deve ser detectada
    tampered_cfg = tmp_path / cfg_path.name
    tampered_cfg.write_text("hostname HACKED\n", encoding="utf-8")
    ok_bad, msg_bad = verify_backup_manifest_pair(tampered_cfg, manifest_path)
    assert ok_bad is False
    assert "Tamanho" in msg_bad or "SHA-256" in msg_bad


def test_r02_idempotencia_diferencia_persistencia_divergente_e_nao_comprovada(isolated_client, monkeypatch):
    client, _, _ = isolated_client

    # Caso 1: Hostname ativo conforme, startup-config divergente -> NAO afirma persisted=True
    conn_host_div = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": "VLAN Name Status Ports\n---- ---- ---- ----\n1 default active Et0/1\n99 GERENCIA active Et0/0\n",
            "show ip interface brief": INT_BRIEF_BASE,
            "show startup-config | include ^hostname": "hostname SWITCH_ANTIGO",
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_host_div)
    res_host = client.configure_hostname("SWITCH_AUTOMACAO")
    assert res_host["changed"] is False
    assert res_host["operational_compliant"] is True
    assert res_host["persisted"] is False
    assert res_host["saved_startup"] is False
    assert res_host["persistence_status"] == "divergente"
    assert conn_host_div.save_called == 0

    # Caso 2: VLAN ativa conforme + startup-config da porta conforme -> nao comprova vlan.dat sozinho
    vlan_50 = (
        "VLAN Name Status Ports\n"
        "---- ---- ---- ----\n"
        "1 default active Et0/1\n"
        "50 VLAN_SEGURANCA active Et0/3\n"
        "99 GERENCIA active Et0/0\n"
    )
    conn_vlan_partial = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": vlan_50,
            "show ip interface brief": INT_BRIEF_BASE,
            "show startup-config | section interface Ethernet0/3": "interface Ethernet0/3\n switchport access vlan 50",
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_vlan_partial)
    res_vlan = client.configure_vlan(50, "VLAN_SEGURANCA", interface="Ethernet0/3")
    assert res_vlan["changed"] is False
    assert res_vlan["operational_compliant"] is True
    assert res_vlan["persisted"] is False
    assert res_vlan["persistence_status"] == "parcial_startup_confirmado_vlan_dat_nao_verificado"

    # Caso 3: VLAN ativa conforme (sem interface) -> vlan.dat nao verificavel via startup-config
    conn_vlan_unverified = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": vlan_50,
            "show ip interface brief": INT_BRIEF_BASE,
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_vlan_unverified)
    res_unverified = client.configure_vlan(50, "VLAN_SEGURANCA")
    assert res_unverified["changed"] is False
    assert res_unverified["operational_compliant"] is True
    assert res_unverified["persisted"] is False
    assert res_unverified["persistence_status"] == "nao_verificada"

    # Caso 4: VLAN+porta ativa conforme, mas startup-config da porta ausente/divergente -> divergente
    conn_vlan_div = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": vlan_50,
            "show ip interface brief": INT_BRIEF_BASE,
            "show startup-config | section interface Ethernet0/3": "interface Ethernet0/3\n switchport access vlan 10",
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_vlan_div)
    res_div = client.configure_vlan(50, "VLAN_SEGURANCA", interface="Ethernet0/3")
    assert res_div["changed"] is False
    assert res_div["operational_compliant"] is True
    assert res_div["persisted"] is False
    assert res_div["persistence_status"] == "divergente"


def test_r03_comparacao_exata_rejeita_vlan_100_e_interface_errada(isolated_client, monkeypatch):
    from src.validators import check_interface_vlan_in_config

    ok_100, _ = check_interface_vlan_in_config(
        "interface Ethernet0/1\n switchport access vlan 100\n",
        "Et0/1",
        10,
    )
    assert ok_100 is False

    ok_wrong_iface, _ = check_interface_vlan_in_config(
        "interface Ethernet0/2\n switchport access vlan 10\n!\ninterface Ethernet0/1\n switchport mode access\n",
        "Et0/1",
        10,
    )
    assert ok_wrong_iface is False

    client, _, _ = isolated_client
    vlan_before = (
        "VLAN Name Status Ports\n"
        "---- ---- ---- ----\n"
        "1 default active Et0/1\n"
        "99 GERENCIA active Et0/0\n"
    )
    vlan_after = (
        "VLAN Name Status Ports\n"
        "---- ---- ---- ----\n"
        "1 default active\n"
        "10 VLAN_DADOS active Et0/1\n"
        "99 GERENCIA active Et0/0\n"
    )
    applied = {"done": False}
    conn_bad_startup = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": lambda: vlan_after if applied["done"] else vlan_before,
            "show ip interface brief": INT_BRIEF_BASE,
            "show running-config": "!\nhostname SWITCH_AUTOMACAO\n!\nend\n",
            "show startup-config | section interface Ethernet0/1": "interface Ethernet0/1\n switchport access vlan 100",
        },
        config_return=lambda cmds: applied.__setitem__("done", True) or "",
        save_return="[OK]",
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_bad_startup)
    with pytest.raises(SwitchAutomationError, match="startup-config") as exc_info:
        client.configure_vlan(10, "VLAN_DADOS", interface="Et0/1")
    assert exc_info.value.stage == "persistence"


def test_r04_leitura_truncada_e_remocao_inconclusiva_nao_gravam(isolated_client, monkeypatch):
    client, _, _ = isolated_client

    # Leitura truncada faltando VLAN de gerencia (99) deve falhar antes de aplicar ou confirmar
    conn_truncated = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": "VLAN Name Status Ports\n---- ---- ---- ----\n1 default active Et0/1\n",
            "show ip interface brief": INT_BRIEF_BASE,
        }
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_truncated)
    with pytest.raises(SwitchAutomationError, match="truncada"):
        client.get_state()

    # Remocao onde show vlan id 50 retorna resposta vazia/inconclusiva nao pode executar save_config
    vlan_before = (
        "VLAN Name Status Ports\n"
        "---- ---- ---- ----\n"
        "1 default active Et0/1\n"
        "50 VLAN_SEGURANCA active Et0/3\n"
        "99 GERENCIA active Et0/0\n"
    )
    vlan_after = (
        "VLAN Name Status Ports\n"
        "---- ---- ---- ----\n"
        "1 default active Et0/1\n"
        "99 GERENCIA active Et0/0\n"
    )
    removed = {"done": False}
    conn_inconclusive = FakeNetmikoConn(
        responses={
            "show running-config | include ^hostname": "hostname SWITCH_AUTOMACAO",
            "show vlan brief": lambda: vlan_after if removed["done"] else vlan_before,
            "show ip interface brief": INT_BRIEF_BASE,
            "show running-config": "!\nhostname SWITCH_AUTOMACAO\n!\nend\n",
            "show vlan id 50": "",
        },
        config_return=lambda cmds: removed.__setitem__("done", True) or "",
        save_return="[OK]",
    )
    monkeypatch.setattr(switch_client, "ConnectHandler", lambda **kw: conn_inconclusive)
    with pytest.raises(SwitchAutomationError, match="inconclusiv"):
        client.remove_vlan(50)
    assert conn_inconclusive.save_called == 0
