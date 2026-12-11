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
            "show vlan brief": "VLAN Name Status Ports\n---- ---- ---- ----\n50 VLAN_SEGURANÇA active Et0/3\n99 GERENCIA active Et0/0\n",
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
