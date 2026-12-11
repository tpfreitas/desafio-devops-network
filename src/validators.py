import hashlib
import json
import math
import re
from pathlib import Path

RESERVED_VLANS = {1, 1002, 1003, 1004, 1005}

CLI_ERROR_PATTERNS = (
    "% invalid input",
    "% incomplete command",
    "% ambiguous command",
    "%error",
    "%aborting",
    "command authorization failed",
    "invalid vlan",
)


def validate_hostname(hostname: str) -> tuple[bool, str]:
    value = hostname.strip()
    if not value:
        return False, "O hostname não pode ficar vazio."
    if len(value) > 63:
        return False, "O hostname deve ter no máximo 63 caracteres."
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*[A-Za-z0-9]|[A-Za-z]", value):
        return (
            False,
            "Use apenas letras, números, hífen ou underline (começando com letra e sem terminar com símbolo).",
        )
    return True, "Hostname válido."


def parse_strict_vlan_id(raw_id: object) -> int:
    """Converte ID de VLAN de forma estrita, rejeitando booleanos, nulos, strings invalidas e fracoes."""
    if raw_id is None or isinstance(raw_id, bool):
        raise ValueError("ID de VLAN não pode ser nulo nem booleano.")
    if isinstance(raw_id, float):
        if math.isnan(raw_id) or not raw_id.is_integer():
            raise ValueError(f"ID de VLAN fracionário '{raw_id}' não é permitido.")
        return int(raw_id)
    if isinstance(raw_id, int):
        return raw_id
    if isinstance(raw_id, str):
        stripped = raw_id.strip()
        if not re.fullmatch(r"-?\d+", stripped):
            raise ValueError(f"ID de VLAN '{raw_id}' deve ser um número inteiro válido.")
        return int(stripped)
    raise ValueError(f"Tipo inválido para ID de VLAN: {type(raw_id).__name__}")


def validate_vlan_id(
    vlan_id: int,
    mgmt_vlan_id: int = 99,
    for_removal: bool = False,
) -> tuple[bool, str]:
    if not isinstance(vlan_id, int) or isinstance(vlan_id, bool) or vlan_id < 1 or vlan_id > 4094:
        return False, "O ID da VLAN deve ser um número inteiro entre 1 e 4094."
    if vlan_id in RESERVED_VLANS:
        return False, f"A VLAN {vlan_id} é reservada pelo sistema Cisco e não pode ser alterada."
    if for_removal and vlan_id == mgmt_vlan_id:
        return (
            False,
            f"A VLAN {mgmt_vlan_id} é usada para gerência SSH do switch e não pode ser removida.",
        )
    return True, "VLAN ID válido."


def validate_vlan_name(name: str) -> tuple[bool, str]:
    value = name.strip()
    if not value:
        return False, "O nome da VLAN não pode ficar vazio."
    if len(value) > 32:
        return False, "O nome da VLAN deve ter no máximo 32 caracteres."
    if not re.fullmatch(r"[A-Za-z0-9_Çç-]+", value):
        return (
            False,
            "Use apenas letras (incluindo Ç/ç), números, hífen (-) ou underline (_), sem espaços.",
        )
    return True, "Nome de VLAN válido."


def has_cli_error(output: str) -> str | None:
    for raw_line in output.splitlines():
        line = raw_line.strip()
        lower = line.lower()
        if any(pattern in lower for pattern in CLI_ERROR_PATTERNS):
            return line
    return None


def parse_hostname(running_config: str) -> str:
    for line in running_config.splitlines():
        match = re.match(r"^\s*hostname\s+(\S+)", line)
        if match:
            return match.group(1)
    return ""


def parse_vlan_brief(output: str, strict: bool = True) -> list[dict]:
    if not output or not output.strip():
        if strict:
            raise ValueError("Saída vazia ao consultar 'show vlan brief'.")
        return []

    cli_err = has_cli_error(output)
    if cli_err:
        raise ValueError(f"Switch retornou erro em 'show vlan brief': {cli_err}")

    vlans: list[dict] = []
    current: dict | None = None
    saw_header = False
    saw_separator = False

    for raw_line in output.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue
        if re.match(r"^VLAN\s+Name\s+Status", line):
            saw_header = True
            continue
        if re.match(r"^-{4,}\s+-{4,}", line):
            saw_separator = True
            continue

        match = re.match(r"^(\d+)\s+(\S+)\s+(active|act/unsup|suspended|act/lshut|unsup)(?:\s+(.*))?$", line)
        if match:
            vid = int(match.group(1))
            if vid < 1 or vid > 4094:
                raise ValueError(f"ID de VLAN inválido em 'show vlan brief': {vid}")
            if current:
                vlans.append(current)
            current = {
                "id": vid,
                "name": match.group(2),
                "status": match.group(3),
                "ports": (match.group(4) or "").strip(),
            }
        elif current and line.startswith(" "):
            extra_ports = line.strip()
            if extra_ports:
                if not re.fullmatch(r"(?:[A-Za-z]{2}\d+(?:/\d+)*(?:,\s*)?)+", extra_ports):
                    raise ValueError(f"Linha de continuação suspeita ou truncada em 'show vlan brief': {extra_ports}")
                if current["ports"]:
                    current["ports"] = f"{current['ports']}, {extra_ports}"
                else:
                    current["ports"] = extra_ports
        elif strict:
            raise ValueError(f"Linha inesperada ou incompleta em 'show vlan brief': {line.strip()}")

    if current:
        vlans.append(current)

    if strict and (not saw_header or not saw_separator or not vlans):
        raise ValueError("Saída de 'show vlan brief' incompleta ou sem estrutura válida.")

    return vlans


def check_vlan_table_completeness(vlans: list[dict], mgmt_vlan_id: int = 99) -> tuple[bool, str]:
    """Verifica marcadores minimos de integridade da tabela VLAN sem depender de contagem fixa."""
    ids = {v["id"] for v in vlans}
    if 1 not in ids:
        return False, "Tabela de VLANs incompleta: VLAN 1 (default) ausente."
    if mgmt_vlan_id not in ids:
        return False, f"Tabela de VLANs possivelmente truncada: VLAN de gerência {mgmt_vlan_id} ausente."
    return True, "Tabela de VLANs consistente."


def parse_vlan_id_not_found(output: str, vlan_id: int) -> tuple[bool, str]:
    """Confirma explicitamente se 'show vlan id <id>' comprova ausencia da VLAN."""
    if not output or not output.strip():
        return False, f"Leitura vazia ao confirmar 'show vlan id {vlan_id}' (resultado inconclusivo)."
    lower = output.lower()
    if f"vlan id {vlan_id} not found" in lower or f"vlan {vlan_id} not found" in lower:
        return True, "Ausência confirmada explicitamente pelo switch."
    cli_err = has_cli_error(output)
    if cli_err:
        return False, f"Erro CLI ao confirmar 'show vlan id {vlan_id}': {cli_err}"
    return False, f"Resposta inconclusiva ao consultar 'show vlan id {vlan_id}'."


def check_interface_vlan_in_config(config_text: str, interface_name: str, vlan_id: int) -> tuple[bool, str]:
    """Verifica no bloco exato da interface se o switchport access vlan possui o ID inteiro exato."""
    if not config_text or not config_text.strip():
        return False, "Configuração persistida vazia ao validar interface."

    target_short = short_interface_name(interface_name).lower()
    current_block: str | None = None
    found_block = False
    found_vlan: int | None = None

    for raw_line in config_text.splitlines():
        line = raw_line.strip()
        iface_match = re.match(r"^interface\s+(\S+)", line, flags=re.IGNORECASE)
        if iface_match:
            block_name = short_interface_name(iface_match.group(1)).lower()
            current_block = block_name
            if current_block == target_short:
                found_block = True
            continue

        if line in {"!", "end"}:
            current_block = None
            continue

        if current_block == target_short:
            vlan_match = re.fullmatch(r"switchport\s+access\s+vlan\s+(\d+)", line, flags=re.IGNORECASE)
            if vlan_match:
                found_vlan = int(vlan_match.group(1))

    if not found_block:
        return False, f"Bloco 'interface {interface_name}' não encontrado no startup-config."
    if found_vlan is None:
        return False, f"Diretiva 'switchport access vlan' ausente no bloco da interface {interface_name} no startup-config."
    if found_vlan != vlan_id:
        return (
            False,
            f"Startup-config da interface {interface_name} aponta para VLAN {found_vlan}, diferente da esperada ({vlan_id}).",
        )
    return True, f"Interface {interface_name} confirmada na VLAN {vlan_id} no startup-config."


def find_interfaces_with_access_vlan(config_text: str, vlan_id: int) -> list[str]:
    """Lista interfaces cujo bloco no config referencia exatamente switchport access vlan <vlan_id>."""
    matches: list[str] = []
    current_iface: str | None = None
    for raw_line in config_text.splitlines():
        line = raw_line.strip()
        iface_match = re.match(r"^interface\s+(\S+)", line, flags=re.IGNORECASE)
        if iface_match:
            current_iface = iface_match.group(1)
            continue
        if line in {"!", "end"}:
            current_iface = None
            continue
        if current_iface:
            vlan_match = re.fullmatch(r"switchport\s+access\s+vlan\s+(\d+)", line, flags=re.IGNORECASE)
            if vlan_match and int(vlan_match.group(1)) == vlan_id:
                matches.append(current_iface)
    return matches


def verify_backup_manifest_pair(cfg_path: Path, manifest_path: Path) -> tuple[bool, str]:
    """Confere se tamanho e SHA-256 no manifesto batem exatamente com os bytes do .cfg."""
    if not cfg_path.is_file():
        return False, f"Arquivo de backup ausente: {cfg_path.name}"
    if not manifest_path.is_file():
        return False, f"Arquivo de manifesto ausente: {manifest_path.name}"

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return False, f"Manifesto JSON inválido ({manifest_path.name}): {exc}"

    if manifest.get("backup_file") != cfg_path.name:
        return False, f"Manifesto aponta para '{manifest.get('backup_file')}', esperado '{cfg_path.name}'."

    raw_bytes = cfg_path.read_bytes()
    actual_size = len(raw_bytes)
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()

    if manifest.get("size_bytes") != actual_size:
        return False, f"Tamanho divergente no manifesto ({manifest.get('size_bytes')} vs {actual_size} bytes)."
    if manifest.get("sha256") != actual_sha:
        return False, f"SHA-256 divergente no manifesto ({manifest.get('sha256')} vs {actual_sha})."
    return True, "Par backup/manifesto íntegro."


def parse_ip_int_brief(output: str, strict: bool = True) -> list[str]:
    if not output or not output.strip():
        if strict:
            raise ValueError("Saída vazia ao consultar 'show ip interface brief'.")
        return []

    cli_err = has_cli_error(output)
    if cli_err:
        raise ValueError(f"Switch retornou erro em 'show ip interface brief': {cli_err}")

    interfaces: list[str] = []
    saw_header = False
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("Interface"):
            saw_header = True
            continue
        parts = line.split()
        if parts and parts[0].startswith(("Et", "Gi", "Fa", "Te")):
            interfaces.append(parts[0])

    if strict and (not saw_header or not interfaces):
        raise ValueError("Saída de 'show ip interface brief' incompleta ou sem interfaces.")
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


def sanitize_config_text(text: str) -> str:
    """Mascara senhas e segredos de configuracao Cisco para exibicao segura."""
    redacted_lines = []
    for line in text.splitlines():
        line_sub = re.sub(
            r"^(\s*(?:enable\s+secret|enable\s+password|username\s+\S+(?:\s+privilege\s+\d+)?\s+(?:secret|password)|password|key|key-string)\s+).*$",
            r"\1<REDACTED>",
            line,
            flags=re.IGNORECASE,
        )
        redacted_lines.append(line_sub)
    return "\n".join(redacted_lines) + ("\n" if text.endswith("\n") else "")


def validate_desired_config_data(data: object, mgmt_vlan_id: int = 99) -> dict:
    if not isinstance(data, dict):
        raise ValueError("O padrão desejado deve ser um objeto JSON com 'hostname' e 'vlans'.")

    hostname = str(data.get("hostname") or "").strip()
    ok_host, msg_host = validate_hostname(hostname)
    if not ok_host:
        raise ValueError(f"Hostname inválido no padrão desejado: {msg_host}")

    raw_vlans = data.get("vlans")
    if not isinstance(raw_vlans, list) or not raw_vlans:
        raise ValueError("O padrão desejado deve conter uma lista não vazia em 'vlans'.")

    seen_ids: set[int] = set()
    clean_vlans: list[dict] = []

    for idx, item in enumerate(raw_vlans, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Item {idx} de 'vlans' deve ser um objeto.")
        try:
            vid = parse_strict_vlan_id(item.get("id"))
        except ValueError as exc:
            raise ValueError(f"ID de VLAN inválido no item {idx} do padrão desejado: {exc}") from exc

        ok_id, msg_id = validate_vlan_id(vid, mgmt_vlan_id=mgmt_vlan_id)
        if not ok_id:
            raise ValueError(f"VLAN {vid} inválida no padrão desejado: {msg_id}")
        if vid in seen_ids:
            raise ValueError(f"VLAN {vid} duplicada no padrão desejado.")
        seen_ids.add(vid)

        vname = str(item.get("name") or "").strip()
        ok_name, msg_name = validate_vlan_name(vname)
        if not ok_name:
            raise ValueError(f"Nome inválido para VLAN {vid} no padrão desejado: {msg_name}")

        raw_ports = item.get("ports", "")
        if isinstance(raw_ports, list):
            ports_str = ", ".join(short_interface_name(str(p)) for p in raw_ports if str(p).strip())
        else:
            ports_str = ", ".join(
                short_interface_name(p) for p in str(raw_ports or "").split(",") if p.strip()
            )

        if vid != mgmt_vlan_id:
            port_list = [p.strip().lower() for p in ports_str.split(",") if p.strip()]
            if "et0/0" in port_list:
                raise ValueError(
                    f"A porta de gerência Et0/0 não pode ser atribuída à VLAN {vid} no padrão desejado."
                )

        clean_vlans.append({"id": vid, "name": vname, "ports": ports_str})

    return {"hostname": hostname, "vlans": clean_vlans}


def load_desired_config_file(path: Path, mgmt_vlan_id: int = 99) -> dict:
    if not path.is_file():
        raise ValueError(f"Arquivo de padrão desejado não encontrado: {path.name}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Arquivo {path.name} possui JSON inválido: {exc}") from exc
    return validate_desired_config_data(raw, mgmt_vlan_id=mgmt_vlan_id)


def check_compliance(
    current_state: dict,
    expected_hostname: str,
    expected_vlans: list[dict],
    mgmt_vlan_id: int = 99,
    check_unexpected_vlans: bool = True,
) -> list[dict]:
    """Compara o estado real do switch com a configuração desejada e lista divergências."""
    actual_host = str(current_state.get("hostname") or "").strip()
    actual_vlan_list = current_state.get("vlans") or []
    if not actual_host or not actual_vlan_list:
        raise ValueError("Estado atual do switch incompleto para comparação de conformidade.")

    validated = validate_desired_config_data(
        {"hostname": expected_hostname, "vlans": expected_vlans},
        mgmt_vlan_id=mgmt_vlan_id,
    )

    divergences: list[dict] = []
    target_host = validated["hostname"]
    if actual_host != target_host:
        divergences.append(
            {
                "tipo": "Hostname",
                "item": "hostname",
                "esperado": target_host,
                "encontrado": actual_host,
                "detalhe": "Hostname do switch diferente do padrão desejado.",
            }
        )

    actual_vlans = {v["id"]: v for v in actual_vlan_list}
    expected_ids: set[int] = set()

    for exp in validated["vlans"]:
        vid = int(exp["id"])
        vname = exp["name"]
        expected_ids.add(vid)
        exp_ports = [short_interface_name(p) for p in exp["ports"].split(",") if p.strip()]

        actual = actual_vlans.get(vid)
        if not actual:
            divergences.append(
                {
                    "tipo": "VLAN",
                    "item": f"VLAN {vid}",
                    "esperado": f"{vname} (active)",
                    "encontrado": "Ausente",
                    "detalhe": f"VLAN {vid} ({vname}) não está configurada no switch.",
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
                    "detalhe": f"Nome da VLAN {vid} fora do padrão.",
                }
            )

        if actual["status"] != "active":
            divergences.append(
                {
                    "tipo": "VLAN",
                    "item": f"VLAN {vid} (Status)",
                    "esperado": "active",
                    "encontrado": actual["status"],
                    "detalhe": f"VLAN {vid} não está ativa.",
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
                    "tipo": "VLAN não padrão",
                    "item": f"VLAN {vid}",
                    "esperado": "Não existir",
                    "encontrado": f"{actual['name']} ({actual['status']})",
                    "detalhe": f"Configuração não padrão encontrada: VLAN {vid} ({actual['name']}) não consta no desejado.",
                }
            )

    return divergences
