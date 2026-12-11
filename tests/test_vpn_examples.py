import importlib.util
from pathlib import Path
import pytest


def _load_module(rel_path: str, name: str):
    path = Path(__file__).resolve().parent.parent / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_vpn_spec_169_255_1_0_30_valido():
    mod = _load_module("docs/vpn-exemplos/vpn_automation_example.py", "vpn_auto")
    mod.validate_vpn_spec(mod.VPN_SPEC)
    assert mod.VPN_SPEC["tunnel_cidr"] == "169.255.1.0/30"


def test_vpn_spec_rejeita_rede_broadcast_e_sobreposicao():
    mod = _load_module("docs/vpn-exemplos/vpn_automation_example.py", "vpn_auto")

    bad_net = dict(mod.VPN_SPEC, fortigate_tunnel_ip="169.255.1.0")
    with pytest.raises(ValueError, match="host validos"):
        mod.validate_vpn_spec(bad_net)

    bad_bcast = dict(mod.VPN_SPEC, paloalto_tunnel_ip="169.255.1.3")
    with pytest.raises(ValueError, match="host validos"):
        mod.validate_vpn_spec(bad_bcast)

    bad_overlap = dict(mod.VPN_SPEC, paloalto_lan="10.10.1.0/24")
    with pytest.raises(ValueError, match="sobrepor"):
        mod.validate_vpn_spec(bad_overlap)


def test_paloalto_commit_assincrono_polling(monkeypatch):
    mod = _load_module("docs/vpn-exemplos/vpn_automation_example.py", "vpn_auto")
    calls = []

    class FakeResp:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            return None

    def fake_post(url, data=None, timeout=10):
        calls.append(("POST", data.get("type")))
        if data.get("type") == "config":
            return FakeResp("<response status='success'/>")
        return FakeResp("<response status='success'><result><job>42</job></result></response>")

    poll_count = {"n": 0}

    def fake_get(url, params=None, timeout=10):
        poll_count["n"] += 1
        calls.append(("GET", poll_count["n"]))
        if poll_count["n"] == 1:
            return FakeResp("<response status='success'><result><job><status>ACT</status></job></result></response>")
        return FakeResp("<response status='success'><result><job><status>FIN</status><result>OK</result></job></result></response>")

    monkeypatch.setattr(mod.requests, "post", fake_post)
    monkeypatch.setattr(mod.requests, "get", fake_get)
    monkeypatch.setattr(mod.time, "sleep", lambda _: None)

    result = mod.configure_paloalto_and_commit("198.51.100.10", "key", mod.VPN_SPEC)
    assert result == "OK"
    assert poll_count["n"] == 2


def test_check_tcp_connectivity_porta_fechada_e_loss_parser():
    mod = _load_module("docs/vpn-exemplos/test_vpn_connectivity.py", "vpn_conn")
    ok, msg = mod.check_tcp_connectivity("127.0.0.1", 65432, source="127.0.0.1", timeout=0.3)
    assert ok is False
    assert "Falha TCP" in msg
    assert mod.parse_ping_packet_loss("4 packets transmitted, 4 received, 0.0% packet loss") == 0.0
    assert mod.parse_ping_packet_loss("4 packets transmitted, 2 received, 50% packet loss") == 50.0


def test_r07_rollback_fortigate_aciona_reversao_se_phase2_falhar_e_registra_status(monkeypatch):
    mod = _load_module("docs/vpn-exemplos/vpn_automation_example.py", "vpn_auto")
    fg_calls = []
    alerts = []

    def fake_fg_request(method, url, token, payload=None):
        fg_calls.append((method, url))
        if method == "POST" and "phase2-interface" in url:
            raise RuntimeError("Falha simulada na Phase 2")
        return {"status": "success"}

    monkeypatch.setattr(mod, "_fg_request", fake_fg_request)
    monkeypatch.setattr(
        mod,
        "send_alert",
        lambda level, cid, msg, webhook_url="": alerts.append((level, msg)),
    )
    monkeypatch.setenv("FORTIGATE_HOST", "203.0.113.10")
    monkeypatch.setenv("FORTIGATE_API_TOKEN", "fake-token")
    monkeypatch.setenv("PALOALTO_HOST", "198.51.100.10")
    monkeypatch.setenv("PALOALTO_API_KEY", "fake-key")
    monkeypatch.setenv("VPN_PSK", "fake-psk")

    with pytest.raises(RuntimeError, match="Phase 2"):
        mod.main()

    assert any(
        m == "DELETE" and u.endswith("/vpn.ipsec/phase1-interface/VPN-MATRIZ-FILIAL")
        for m, u in fg_calls
    )
    assert any(lvl == "WARNING" and "iniciado" in msg for lvl, msg in alerts)
    assert any(lvl == "ERROR" and "rollback concluido" in msg for lvl, msg in alerts)

    # Tambem testa rollback_fortigate quando apenas parte dos objetos e revertida
    def fake_fg_partial_rollback(method, url, token, payload=None):
        if method == "DELETE" and "phase1-interface" in url:
            raise RuntimeError("Erro ao remover phase1")
        return {"status": "success"}

    monkeypatch.setattr(mod, "_fg_request", fake_fg_partial_rollback)
    rb_partial = mod.rollback_fortigate(
        "203.0.113.10",
        "fake-token",
        [("vpn.ipsec/phase1-interface", "VPN-1"), ("vpn.ipsec/phase2-interface", "VPN-1-P2")],
    )
    assert rb_partial["status"] == "parcial"
    assert len(rb_partial["reverted"]) == 1
    assert len(rb_partial["failed"]) == 1


def test_r13_paloalto_commit_sem_alteracoes_vs_inesperado_sem_job(monkeypatch):
    mod = _load_module("docs/vpn-exemplos/vpn_automation_example.py", "vpn_auto")

    class FakeResp:
        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            return None

    # Caso 1: resposta legitima sem alteracoes pendentes
    def fake_post_no_changes(url, data=None, timeout=10):
        if data.get("type") == "config":
            return FakeResp("<response status='success'/>")
        return FakeResp("<response status='success'><msg>There are no changes to commit.</msg></response>")

    monkeypatch.setattr(mod.requests, "post", fake_post_no_changes)
    assert mod.configure_paloalto_and_commit("198.51.100.10", "key", mod.VPN_SPEC) == "NO_CHANGES"

    # Caso 2: resposta inesperada sem identificador de job nao pode retornar sucesso
    def fake_post_unexpected(url, data=None, timeout=10):
        if data.get("type") == "config":
            return FakeResp("<response status='success'/>")
        return FakeResp("<response status='success'><result/></response>")

    monkeypatch.setattr(mod.requests, "post", fake_post_unexpected)
    with pytest.raises(RuntimeError, match="sem identificador de job"):
        mod.configure_paloalto_and_commit("198.51.100.10", "key", mod.VPN_SPEC)
