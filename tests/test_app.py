from pathlib import Path
from streamlit.testing.v1 import AppTest

from src import app as app_module
from src.switch_client import SwitchAutomationError

APP_PATH = str(Path(__file__).resolve().parent.parent / "src" / "app.py")


def test_app_renderiza_cinco_abas_sem_erros():
    at = AppTest.from_file(APP_PATH).run()
    assert not at.exception
    assert len(at.tabs) == 5


def test_app_invalida_conformidade_antiga_apos_timeout(monkeypatch):
    def fake_get_state(self):
        raise SwitchAutomationError("Timeout simulado ao conectar", stage="transport")

    monkeypatch.setattr(app_module.CiscoSwitchClient, "get_state", fake_get_state)

    at = AppTest.from_file(APP_PATH)
    at.session_state["switch_state"] = {
        "hostname": "SWITCH_AUTOMACAO",
        "vlans": [{"id": 99, "name": "GERENCIA", "status": "active", "ports": "Et0/0"}],
        "interfaces": ["Ethernet0/0"],
        "raw_vlan_brief": "VLAN Name Status Ports\n99 GERENCIA active Et0/0",
        "target": "192.0.2.10:2222",
        "queried_at": "2026-12-10T21:00:00-03:00",
    }
    at.session_state["state_target"] = "192.168.139.128:2222"
    at.session_state["last_compliance"] = {
        "compliant": True,
        "state": at.session_state["switch_state"],
        "divergences": [],
        "checked_at": "2026-12-10T21:00:00-03:00",
        "expected_hostname": "SWITCH_AUTOMACAO",
        "expected_vlans": [],
    }

    at.run()
    at.sidebar.button[0].click().run()

    assert not at.exception
    assert "switch_state" not in at.session_state
    assert "last_compliance" not in at.session_state
    assert any("Timeout simulado" in e.value for e in at.error)
    assert not any("Configuração em conformidade" in s.value for s in at.success)


def test_app_rejeita_desired_config_corrompido_sem_fallback(tmp_path, monkeypatch):
    bad_file = tmp_path / "desired_config.json"
    bad_file.write_text("{json invalido", encoding="utf-8")
    monkeypatch.setenv("DESIRED_CONFIG_PATH", str(bad_file))

    at = AppTest.from_file(APP_PATH).run()
    assert not at.exception
    assert any("JSON inválido" in e.value for e in at.error)


def test_r10_formata_timestamp_iso_com_timezone_sem_cortar_offset():
    from datetime import datetime

    ts = "2026-12-11T12:34:56-03:00"
    formatted = app_module.format_timestamp_local(ts)
    expected = datetime.fromisoformat(ts).astimezone().strftime("%d/%m %H:%M:%S")
    assert formatted == expected
    assert "-03:00" not in formatted
    assert app_module.format_timestamp_local("-") == "-"
    assert app_module.format_timestamp_local(None) == "-"


def test_r05_invalida_conformidade_ao_editar_parametros_na_interface():
    from src.validators import load_desired_config_file

    baseline_payload = load_desired_config_file(app_module.DESIRED_CONFIG_PATH)
    at = AppTest.from_file(APP_PATH)
    at.session_state["last_compliance"] = {
        "compliant": True,
        "state": {
            "hostname": baseline_payload["hostname"],
            "vlans": [{"id": 10, "name": "VLAN_DADOS", "status": "active", "ports": "Et0/1"}],
            "interfaces": ["Et0/0", "Et0/1"],
            "target": "192.168.139.128:2222",
            "queried_at": "2026-12-11T10:00:00-03:00",
        },
        "divergences": [],
        "checked_at": "2026-12-11T10:00:00-03:00",
        "expected_hostname": baseline_payload["hostname"],
        "expected_vlans": baseline_payload["vlans"],
        "checked_target": "192.168.139.128:2222",
        "check_unexpected_vlans": True,
        "desired_file_sha256": app_module._desired_file_sha256(app_module.DESIRED_CONFIG_PATH),
        "validated_payload": baseline_payload,
    }
    at.run()
    assert any("Configuração em conformidade!" in s.value for s in at.success)

    # Editar hostname esperado ou checkbox deve invalidar resultado verde anterior
    at.text_input(key="compliance_hostname").set_value("OUTRO_SWITCH").run()
    assert not at.exception
    assert "last_compliance" not in at.session_state
    assert not any("Configuração em conformidade!" in s.value for s in at.success)
    assert any("invalidado" in i.value for i in at.info)

    # Teste unitario complementar da funcao de deteccao para outros campos
    simple_baseline = {
        "hostname": "SWITCH_AUTOMACAO",
        "vlans": [{"id": 10, "name": "VLAN_DADOS", "ports": ["Et0/1"]}],
    }
    comp_valid = {
        "checked_target": "10.0.0.1:22",
        "check_unexpected_vlans": True,
        "desired_file_sha256": "abc",
        "validated_payload": simple_baseline,
    }
    assert (
        app_module.check_compliance_staleness(
            comp_valid,
            "SWITCH_AUTOMACAO",
            [{"id": 10, "name": "VLAN_DADOS", "ports": "Et0/1"}],
            False,
            "10.0.0.1:22",
            "abc",
        )
        != ""
    )
    assert (
        app_module.check_compliance_staleness(
            comp_valid,
            "SWITCH_AUTOMACAO",
            [{"id": 10, "name": "VLAN_DADOS", "ports": "Et0/2"}],
            True,
            "10.0.0.1:22",
            "abc",
        )
        != ""
    )
