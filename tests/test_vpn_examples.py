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


def test_vpn_spec_rejeita_sobreposicao():
    mod = _load_module("docs/vpn-exemplos/vpn_automation_example.py", "vpn_auto")
    bad = dict(mod.VPN_SPEC, paloalto_lan="10.10.1.0/24")
    with pytest.raises(ValueError, match="sobrepor"):
        mod.validate_vpn_spec(bad)


def test_check_tcp_connectivity_porta_fechada():
    mod = _load_module("docs/vpn-exemplos/test_vpn_connectivity.py", "vpn_conn")
    ok, msg = mod.check_tcp_connectivity("127.0.0.1", 65432, timeout=0.3)
    assert ok is False
    assert "Falha TCP" in msg
