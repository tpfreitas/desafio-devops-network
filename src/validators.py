import re

RESERVED_VLANS = {1, 1002, 1003, 1004, 1005}


def validate_hostname(hostname: str) -> tuple[bool, str]:
    value = hostname.strip()
    if not value:
        return False, "O hostname nao pode ficar vazio."
    if len(value) > 63:
        return False, "O hostname deve ter no maximo 63 caracteres."
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*[A-Za-z0-9]|[A-Za-z]", value):
        return (
            False,
            "Use apenas letras, numeros, hifen ou underline (comecando com letra e sem terminar com simbolo).",
        )
    return True, "Hostname valido."


def validate_vlan_id(
    vlan_id: int,
    mgmt_vlan_id: int = 99,
    for_removal: bool = False,
) -> tuple[bool, str]:
    if not isinstance(vlan_id, int) or vlan_id < 1 or vlan_id > 4094:
        return False, "O ID da VLAN deve ser um numero inteiro entre 1 e 4094."
    if vlan_id in RESERVED_VLANS:
        return False, f"A VLAN {vlan_id} e reservada pelo sistema Cisco e nao pode ser alterada."
    if for_removal and vlan_id == mgmt_vlan_id:
        return (
            False,
            f"A VLAN {mgmt_vlan_id} e usada para gerencia SSH do switch e nao pode ser removida.",
        )
    return True, "VLAN ID valido."


def validate_vlan_name(name: str) -> tuple[bool, str]:
    value = name.strip()
    if not value:
        return False, "O nome da VLAN nao pode ficar vazio."
    if len(value) > 32:
        return False, "O nome da VLAN deve ter no maximo 32 caracteres."
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        return False, "Use apenas letras, numeros, hifen (-) ou underline (_), sem espacos."
    return True, "Nome de VLAN valido."


def parse_hostname(running_config: str) -> str:
    for line in running_config.splitlines():
        match = re.match(r"^\s*hostname\s+(\S+)", line)
        if match:
            return match.group(1)
    return ""


def parse_vlan_brief(output: str) -> list[dict]:
    vlans: list[dict] = []
    current: dict | None = None

    for raw_line in output.splitlines():
        line = raw_line.rstrip()
        if not line or line.startswith("VLAN ") or line.startswith("----"):
            continue

        match = re.match(r"^(\d+)\s+(\S+)\s+(\S+)\s*(.*)$", line)
        if match:
            if current:
                vlans.append(current)
            current = {
                "id": int(match.group(1)),
                "name": match.group(2),
                "status": match.group(3),
                "ports": match.group(4).strip(),
            }
        elif current and line.startswith(" "):
            extra_ports = line.strip()
            if extra_ports:
                if current["ports"]:
                    current["ports"] = f"{current['ports']}, {extra_ports}"
                else:
                    current["ports"] = extra_ports

    if current:
        vlans.append(current)

    return vlans


def parse_ip_int_brief(output: str) -> list[str]:
    interfaces: list[str] = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("Interface"):
            continue
        parts = line.split()
        if parts and parts[0].startswith(("Et", "Gi", "Fa", "Te")):
            interfaces.append(parts[0])
    return interfaces


def short_interface_name(iface: str) -> str:
    value = iface.strip()
    prefixes = [
        ("TenGigabitEthernet", "Te"),
        ("GigabitEthernet", "Gi"),
        ("FastEthernet", "Fa"),
        ("Ethernet", "Et"),
    ]
    for long_prefix, short_prefix in prefixes:
        if value.lower().startswith(long_prefix.lower()):
            return short_prefix + value[len(long_prefix):]
    return value


def check_compliance(
    current_state: dict,
    expected_hostname: str,
    expected_vlans: list[dict],
    mgmt_vlan_id: int = 99,
    check_unexpected_vlans: bool = True,
) -> list[dict]:
    """Compara o estado real do switch com a configuracao desejada e lista divergencias."""
    divergences: list[dict] = []

    actual_host = current_state.get("hostname", "")
    target_host = expected_hostname.strip()
    if target_host and actual_host != target_host:
        divergences.append(
            {
                "tipo": "Hostname",
                "item": "hostname",
                "esperado": target_host,
                "encontrado": actual_host or "(vazio)",
                "detalhe": "Hostname do switch diferente do padrao desejado.",
            }
        )

    actual_vlans = {v["id"]: v for v in current_state.get("vlans", [])}
    expected_ids: set[int] = set()

    for exp in expected_vlans:
        vid = int(exp["id"])
        vname = str(exp["name"]).strip()
        expected_ids.add(vid)
        raw_ports = exp.get("ports", [])
        if isinstance(raw_ports, str):
            exp_ports = [short_interface_name(p) for p in raw_ports.split(",") if p.strip()]
        else:
            exp_ports = [short_interface_name(str(p)) for p in raw_ports if str(p).strip()]

        actual = actual_vlans.get(vid)
        if not actual:
            divergences.append(
                {
                    "tipo": "VLAN",
                    "item": f"VLAN {vid}",
                    "esperado": f"{vname} (active)",
                    "encontrado": "Ausente",
                    "detalhe": f"VLAN {vid} ({vname}) nao esta configurada no switch.",
                }
            )
            continue

        if actual["name"] != vname:
            divergences.append(
                {
                    "tipo": "VLAN",
                    "item": f"VLAN {vid} (Nome)",
                    "esperado": vname,
                    "encontrado": actual["name"],
                    "detalhe": f"Nome da VLAN {vid} fora do padrao.",
                }
            )

        if actual["status"] != "active":
            divergences.append(
                {
                    "tipo": "VLAN",
                    "item": f"VLAN {vid} (Status)",
                    "esperado": "active",
                    "encontrado": actual["status"],
                    "detalhe": f"VLAN {vid} nao esta ativa.",
                }
            )

        if exp_ports:
            actual_ports = {
                short_interface_name(p)
                for p in actual.get("ports", "").split(",")
                if p.strip()
            }
            missing_ports = [p for p in exp_ports if p not in actual_ports]
            if missing_ports:
                divergences.append(
                    {
                        "tipo": "Porta/VLAN",
                        "item": f"VLAN {vid} (Portas)",
                        "esperado": ", ".join(exp_ports),
                        "encontrado": actual.get("ports") or "(nenhuma)",
                        "detalhe": f"Porta(s) esperada(s) ausente(s) na VLAN {vid}: {', '.join(missing_ports)}.",
                    }
                )

    if check_unexpected_vlans:
        for vid, actual in sorted(actual_vlans.items()):
            if vid in RESERVED_VLANS or vid == mgmt_vlan_id or vid in expected_ids:
                continue
            divergences.append(
                {
                    "tipo": "VLAN nao padrao",
                    "item": f"VLAN {vid}",
                    "esperado": "Nao existir",
                    "encontrado": f"{actual['name']} ({actual['status']})",
                    "detalhe": f"Configuracao nao padrao encontrada: VLAN {vid} ({actual['name']}) nao consta no desejado.",
                }
            )

    return divergences

