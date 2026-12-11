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


def test_validate_hostname_ok():
    assert validate_hostname("SW-CORE-01")[0] is True
    assert validate_hostname("SWITCH_AUTOMACAO")[0] is True
    assert validate_hostname("IOU1")[0] is True


def test_validate_hostname_invalido():
    assert validate_hostname("")[0] is False
    assert validate_hostname("1SW")[0] is False
    assert validate_hostname("SW 01")[0] is False
    assert validate_hostname("SW-01-")[0] is False
    assert validate_hostname("SW_01_")[0] is False
    assert validate_hostname("A" * 64)[0] is False


def test_validate_vlan_id():
    assert validate_vlan_id(10)[0] is True
    assert validate_vlan_id(4094)[0] is True
    assert validate_vlan_id(1)[0] is False
    assert validate_vlan_id(1002)[0] is False
    assert validate_vlan_id(5000)[0] is False
    assert validate_vlan_id(99, mgmt_vlan_id=99, for_removal=False)[0] is True
    assert validate_vlan_id(99, mgmt_vlan_id=99, for_removal=True)[0] is False


def test_validate_vlan_name():
    assert validate_vlan_name("DADOS_TI")[0] is True
    assert validate_vlan_name("VOZ-CORP")[0] is True
    assert validate_vlan_name("")[0] is False
    assert validate_vlan_name("NOME COM ESPACO")[0] is False
    assert validate_vlan_name("X" * 33)[0] is False


def test_parse_hostname():
    cfg = "!\nhostname SW-LAB-01\n!\n"
    assert parse_hostname(cfg) == "SW-LAB-01"
    assert parse_hostname("sem hostname") == ""


def test_parse_vlan_brief():
    sample = """
VLAN Name                             Status    Ports
---- -------------------------------- --------- -------------------------------
1    default                          active    Et0/1, Et0/2, Et0/3, Et1/0
                                                Et1/1, Et1/2
10   DADOS                            active    Et0/2
99   GERENCIA                         active    Et0/0
1002 fddi-default                     act/unsup
"""
    vlans = parse_vlan_brief(sample)
    assert len(vlans) == 4
    assert vlans[0]["id"] == 1
    assert "Et1/1, Et1/2" in vlans[0]["ports"]
    assert vlans[1] == {"id": 10, "name": "DADOS", "status": "active", "ports": "Et0/2"}


def test_parse_ip_int_brief():
    sample = """
Interface              IP-Address      OK? Method Status                Protocol
Ethernet0/0            unassigned      YES unset  up                    up
Vlan99                 10.77.77.2      YES NVRAM  up                    up
"""
    # Formato abreviado usado no IOU
    sample_short = """
Interface              IP-Address      OK? Method Status                Protocol
Et0/0                  unassigned      YES unset  up                    up
Et0/1                  unassigned      YES unset  up                    up
Vlan99                 10.77.77.2      YES NVRAM  up                    up
"""
    assert parse_ip_int_brief(sample) == ["Ethernet0/0"]
    assert parse_ip_int_brief(sample_short) == ["Et0/0", "Et0/1"]


def test_short_interface_name():
    assert short_interface_name("Ethernet0/1") == "Et0/1"
    assert short_interface_name("GigabitEthernet1/0/2") == "Gi1/0/2"
    assert short_interface_name("Et0/2") == "Et0/2"


def test_check_compliance_conforme():
    state = {
        "hostname": "SWITCH_AUTOMACAO",
        "vlans": [
            {"id": 1, "name": "default", "status": "active", "ports": ""},
            {"id": 10, "name": "DADOS_TI", "status": "active", "ports": "Et0/1"},
            {"id": 99, "name": "GERENCIA", "status": "active", "ports": "Et0/0"},
        ],
    }
    expected_vlans = [
        {"id": 10, "name": "DADOS_TI", "ports": ["Et0/1"]},
        {"id": 99, "name": "GERENCIA", "ports": ["Et0/0"]},
    ]
    assert check_compliance(state, "SWITCH_AUTOMACAO", expected_vlans) == []


def test_check_compliance_detecta_divergencias():
    state = {
        "hostname": "SW-LAB-01",
        "vlans": [
            {"id": 1, "name": "default", "status": "active", "ports": ""},
            {"id": 10, "name": "NOME_ERRADO", "status": "active", "ports": ""},
            {"id": 77, "name": "NAO_PADRAO", "status": "active", "ports": ""},
            {"id": 99, "name": "GERENCIA", "status": "active", "ports": "Et0/0"},
        ],
    }
    expected_vlans = [
        {"id": 10, "name": "DADOS_TI", "ports": ["Et0/1"]},
        {"id": 20, "name": "VLAN_VOZ", "ports": ["Et0/2"]},
    ]
    divs = check_compliance(state, "SWITCH_AUTOMACAO", expected_vlans)
    itens = [d["item"] for d in divs]
    assert "hostname" in itens
    assert "VLAN 10 (Nome)" in itens
    assert "VLAN 10 (Portas)" in itens
    assert "VLAN 20" in itens
    assert "VLAN 77" in itens
