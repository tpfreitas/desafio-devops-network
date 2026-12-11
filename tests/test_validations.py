import pytest

from src.validators import (
    check_compliance,
    load_desired_config_file,
    parse_hostname,
    parse_ip_int_brief,
    parse_vlan_brief,
    sanitize_config_text,
    short_interface_name,
    validate_desired_config_data,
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
    assert validate_vlan_name("VLAN_DADOS")[0] is True
    assert validate_vlan_name("VLAN_VOZ")[0] is True
    assert validate_vlan_name("VLAN_SEGURANÇA")[0] is True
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
10   VLAN_DADOS                       active    Et0/1
50   VLAN_SEGURANÇA                   active    Et0/3
99   GERENCIA                         active    Et0/0
1002 fddi-default                     act/unsup
"""
    vlans = parse_vlan_brief(sample)
    assert len(vlans) == 5
    assert vlans[0]["id"] == 1
    assert "Et1/1, Et1/2" in vlans[0]["ports"]
    assert vlans[1] == {"id": 10, "name": "VLAN_DADOS", "status": "active", "ports": "Et0/1"}
    assert vlans[2]["name"] == "VLAN_SEGURANÇA"


def test_parse_vlan_brief_rejeita_vazio_ou_invalido():
    with pytest.raises(ValueError, match="vazia"):
        parse_vlan_brief("")
    with pytest.raises(ValueError, match="incompleta"):
        parse_vlan_brief("texto qualquer sem tabela")
    with pytest.raises(ValueError, match="erro"):
        parse_vlan_brief("% Invalid input detected at '^' marker.")


def test_parse_ip_int_brief():
    sample = """
Interface              IP-Address      OK? Method Status                Protocol
Ethernet0/0            unassigned      YES unset  up                    up
Vlan99                 10.77.77.2      YES NVRAM  up                    up
"""
    sample_short = """
Interface              IP-Address      OK? Method Status                Protocol
Et0/0                  unassigned      YES unset  up                    up
Et0/1                  unassigned      YES unset  up                    up
Vlan99                 10.77.77.2      YES NVRAM  up                    up
"""
    assert parse_ip_int_brief(sample) == ["Ethernet0/0"]
    assert parse_ip_int_brief(sample_short) == ["Et0/0", "Et0/1"]
    with pytest.raises(ValueError):
        parse_ip_int_brief("")


def test_short_interface_name():
    assert short_interface_name("Ethernet0/1") == "Et0/1"
    assert short_interface_name("GigabitEthernet1/0/2") == "Gi1/0/2"
    assert short_interface_name("Et0/2") == "Et0/2"


def test_check_compliance_conforme():
    state = {
        "hostname": "SWITCH_AUTOMACAO",
        "vlans": [
            {"id": 1, "name": "default", "status": "active", "ports": ""},
            {"id": 10, "name": "VLAN_DADOS", "status": "active", "ports": "Et0/1"},
            {"id": 20, "name": "VLAN_VOZ", "status": "active", "ports": "Et0/2"},
            {"id": 50, "name": "VLAN_SEGURANÇA", "status": "active", "ports": "Et0/3"},
            {"id": 99, "name": "GERENCIA", "status": "active", "ports": "Et0/0"},
        ],
    }
    expected_vlans = [
        {"id": 10, "name": "VLAN_DADOS", "ports": ["Et0/1"]},
        {"id": 20, "name": "VLAN_VOZ", "ports": ["Et0/2"]},
        {"id": 50, "name": "VLAN_SEGURANÇA", "ports": ["Et0/3"]},
        {"id": 99, "name": "GERENCIA", "ports": ["Et0/0"]},
    ]
    assert check_compliance(state, "SWITCH_AUTOMACAO", expected_vlans) == []


def test_check_compliance_detecta_divergencias_e_rejeita_estado_vazio():
    with pytest.raises(ValueError, match="incompleto"):
        check_compliance({"hostname": "", "vlans": []}, "SWITCH_AUTOMACAO", [{"id": 10, "name": "VLAN_DADOS"}])

    state = {
        "hostname": "SW-LAB-01",
        "vlans": [
            {"id": 1, "name": "default", "status": "active", "ports": ""},
            {"id": 10, "name": "DADOS_TI", "status": "active", "ports": ""},
            {"id": 77, "name": "NAO_PADRAO", "status": "active", "ports": ""},
            {"id": 99, "name": "GERENCIA", "status": "active", "ports": "Et0/0"},
        ],
    }
    expected_vlans = [
        {"id": 10, "name": "VLAN_DADOS", "ports": ["Et0/1"]},
        {"id": 50, "name": "VLAN_SEGURANÇA", "ports": ["Et0/3"]},
    ]
    divs = check_compliance(state, "SWITCH_AUTOMACAO", expected_vlans)
    itens = [d["item"] for d in divs]
    assert "hostname" in itens
    assert "VLAN 10 (Nome)" in itens
    assert "VLAN 10 (Portas)" in itens
    assert "VLAN 50" in itens
    assert "VLAN 77" in itens


def test_desired_config_validacao_estrita(tmp_path):
    missing = tmp_path / "nao_existe.json"
    with pytest.raises(ValueError, match="não encontrado"):
        load_desired_config_file(missing)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{invalido", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON inválido"):
        load_desired_config_file(bad_json)

    with pytest.raises(ValueError, match="duplicada"):
        validate_desired_config_data(
            {
                "hostname": "SWITCH_AUTOMACAO",
                "vlans": [
                    {"id": 10, "name": "VLAN_DADOS"},
                    {"id": 10, "name": "OUTRA"},
                ],
            }
        )

    with pytest.raises(ValueError, match="Et0/0"):
        validate_desired_config_data(
            {
                "hostname": "SWITCH_AUTOMACAO",
                "vlans": [{"id": 10, "name": "VLAN_DADOS", "ports": "Et0/0"}],
            }
        )


def test_sanitize_config_text():
    raw = (
        "hostname SWITCH_AUTOMACAO\n"
        "enable secret 9 $9$abc123\n"
        "username admin privilege 15 secret 9 $9$xyz789\n"
        "interface Et0/1\n"
    )
    clean = sanitize_config_text(raw)
    assert "$9$abc123" not in clean
    assert "$9$xyz789" not in clean
    assert "enable secret <REDACTED>" in clean
    assert "username admin privilege 15 secret <REDACTED>" in clean


def test_r06_rejeicao_ids_fracionarios_booleanos_nulos_e_duplicados():
    from src.validators import parse_strict_vlan_id

    for bad_val in [10.9, 10.1, -1, 0, 4095, None, True, False, "abc", "10.9", " 10.1 "]:
        assert validate_vlan_id(bad_val)[0] is False, f"Valor deveria ser rejeitado: {bad_val!r}"
        if isinstance(bad_val, bool) or not isinstance(bad_val, int):
            with pytest.raises(ValueError):
                parse_strict_vlan_id(bad_val)

    # Floats com parte decimal zero nao devem quebrar ou converter errado se rejeitados explicitamente:
    with pytest.raises(ValueError, match="duplicada"):
        validate_desired_config_data(
            {
                "hostname": "SWITCH_AUTOMACAO",
                "vlans": [
                    {"id": 10, "name": "VLAN_DADOS"},
                    {"id": "10", "name": "VLAN_DUP"},
                ],
            }
        )
