"""
EXEMPLO DE REFERENCIA (NAO HOMOLOGADO EM LABORATORIO REAL).
Esqueleto de automacao multi-vendor (FortiGate REST API + Palo Alto XML API)
para VPN IPSec com rede de tunel 169.255.1.0/30, polling assincrono de commit e rollback seletivo.
"""

import ipaddress
import os
import time
import uuid
import xml.etree.ElementTree as ET
import requests


VPN_SPEC = {
    "tunnel_name": "VPN-MATRIZ-FILIAL",
    "tunnel_cidr": "169.255.1.0/30",
    "fortigate_tunnel_ip": "169.255.1.1",
    "paloalto_tunnel_ip": "169.255.1.2",
    "fortigate_wan": "203.0.113.10",
    "paloalto_wan": "198.51.100.10",
    "fortigate_lan": "10.10.0.0/16",
    "paloalto_lan": "10.20.0.0/16",
    "ike_version": 2,
    "encryption": "aes256",
    "hash": "sha256",
    "dh_group": 14,
}


def validate_vpn_spec(spec: dict) -> None:
    tunnel_net = ipaddress.ip_network(spec["tunnel_cidr"], strict=True)
    if tunnel_net.prefixlen != 30:
        raise ValueError("A rede do tunel deve ser /30.")

    usable_hosts = set(tunnel_net.hosts())
    fg_ip = ipaddress.ip_address(spec["fortigate_tunnel_ip"])
    pa_ip = ipaddress.ip_address(spec["paloalto_tunnel_ip"])
    if fg_ip not in usable_hosts or pa_ip not in usable_hosts or fg_ip == pa_ip:
        raise ValueError(
            "Os IPs das extremidades devem ser IPs de host validos e distintos dentro do /30 (nao rede/broadcast)."
        )

    fg_wan = ipaddress.ip_address(spec["fortigate_wan"])
    pa_wan = ipaddress.ip_address(spec["paloalto_wan"])
    if fg_wan == pa_wan:
        raise ValueError("Os IPs WAN dos peers nao podem ser iguais.")

    fg_lan = ipaddress.ip_network(spec["fortigate_lan"], strict=True)
    pa_lan = ipaddress.ip_network(spec["paloalto_lan"], strict=True)
    if fg_lan.overlaps(pa_lan) or fg_lan.overlaps(tunnel_net) or pa_lan.overlaps(tunnel_net):
        raise ValueError("As redes locais e a rede do tunel nao podem se sobrepor.")


def send_alert(level: str, correlation_id: str, message: str, webhook_url: str = "") -> None:
    text = f"[{level}] [{correlation_id}] {message}"
    print(text)
    if webhook_url:
        try:
            requests.post(webhook_url, json={"text": text}, timeout=5)
        except requests.RequestException as exc:
            print(f"[WARNING] [{correlation_id}] Falha ao enviar webhook ({type(exc).__name__}).")


def _fg_request(method: str, url: str, token: str, payload: dict | None = None) -> dict:
    resp = requests.request(
        method,
        url,
        headers={"Authorization": f"Bearer {token}"},
        json=payload,
        timeout=10,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") not in (None, "success"):
        raise RuntimeError(f"FortiOS retornou status inesperado: {data}")
    return data


def configure_fortigate(fg_host: str, token: str, psk: str, spec: dict) -> list[tuple[str, str]]:
    """Cria Phase 1 e Phase 2 no FortiGate e retorna a lista de objetos para rollback seletivo."""
    base_url = f"https://{fg_host}/api/v2/cmdb"
    created: list[tuple[str, str]] = []

    p1_name = spec["tunnel_name"]
    phase1 = {
        "name": p1_name,
        "interface": "wan1",
        "ike-version": str(spec["ike_version"]),
        "proposal": f"{spec['encryption']}-{spec['hash']}",
        "dhgrp": str(spec["dh_group"]),
        "remote-gw": spec["paloalto_wan"],
        "psksecret": psk,
        "dpd": "on-idle",
    }
    _fg_request("POST", f"{base_url}/vpn.ipsec/phase1-interface", token, phase1)
    created.append(("vpn.ipsec/phase1-interface", p1_name))

    p2_name = f"{p1_name}-P2"
    phase2 = {
        "name": p2_name,
        "phase1name": p1_name,
        "proposal": f"{spec['encryption']}-{spec['hash']}",
        "pfs": "enable",
        "dhgrp": str(spec["dh_group"]),
        "src-addr-type": "subnet",
        "dst-addr-type": "subnet",
        "src-subnet": str(ipaddress.ip_network(spec["fortigate_lan"]).network_address) + " " + str(ipaddress.ip_network(spec["fortigate_lan"]).netmask),
        "dst-subnet": str(ipaddress.ip_network(spec["paloalto_lan"]).network_address) + " " + str(ipaddress.ip_network(spec["paloalto_lan"]).netmask),
    }
    _fg_request("POST", f"{base_url}/vpn.ipsec/phase2-interface", token, phase2)
    created.append(("vpn.ipsec/phase2-interface", p2_name))

    _fg_request(
        "PUT",
        f"{base_url}/system/interface/{p1_name}",
        token,
        {
            "ip": f"{spec['fortigate_tunnel_ip']} 255.255.255.255",
            "remote-ip": f"{spec['paloalto_tunnel_ip']} 255.255.255.252",
        },
    )
    return created


def rollback_fortigate(fg_host: str, token: str, created_objects: list[tuple[str, str]]) -> None:
    base_url = f"https://{fg_host}/api/v2/cmdb"
    for resource, name in reversed(created_objects):
        try:
            _fg_request("DELETE", f"{base_url}/{resource}/{name}", token)
        except Exception as exc:
            print(f"[WARNING] Falha ao remover {resource}/{name} no rollback FortiGate: {exc}")


def _parse_panos_xml(xml_text: str) -> ET.Element:
    root = ET.fromstring(xml_text)
    if root.attrib.get("status") != "success":
        raise RuntimeError(f"PAN-OS XML API retornou erro: {xml_text.strip()}")
    return root


def configure_paloalto_and_commit(
    pa_host: str,
    api_key: str,
    spec: dict,
    poll_timeout: int = 60,
) -> str:
    endpoint = f"https://{pa_host}/api/"
    xpath = f"/config/devices/entry[@name='localhost.localdomain']/network/tunnel/ipsec/entry[@name='{spec['tunnel_name']}']"
    element = (
        "<auto-key><ike-gateway><entry name='GW-MATRIZ'/></ike-gateway>"
        "<ipsec-crypto-profile>IPSEC-AES256-SHA256</ipsec-crypto-profile></auto-key>"
        "<tunnel-interface>tunnel.1</tunnel-interface>"
    )
    resp = requests.post(
        endpoint,
        data={"type": "config", "action": "set", "key": api_key, "xpath": xpath, "element": element},
        timeout=10,
    )
    resp.raise_for_status()
    _parse_panos_xml(resp.text)

    commit_resp = requests.post(
        endpoint,
        data={"type": "commit", "cmd": "<commit></commit>", "key": api_key},
        timeout=15,
    )
    commit_resp.raise_for_status()
    commit_root = _parse_panos_xml(commit_resp.text)
    job_node = commit_root.find(".//job")
    if job_node is None or not job_node.text:
        return "OK"

    job_id = job_node.text.strip()
    deadline = time.time() + poll_timeout
    while time.time() < deadline:
        job_resp = requests.get(
            endpoint,
            params={"type": "op", "cmd": f"<show><jobs><id>{job_id}</id></jobs></show>", "key": api_key},
            timeout=10,
        )
        job_resp.raise_for_status()
        job_root = _parse_panos_xml(job_resp.text)
        status = (job_root.findtext(".//job/status") or job_root.findtext(".//status") or "").strip()
        result = (job_root.findtext(".//job/result") or "").strip()
        if status == "FIN":
            if result != "OK":
                raise RuntimeError(f"Job de commit {job_id} falhou no PAN-OS com resultado '{result}'.")
            return result
        time.sleep(2)

    raise TimeoutError(f"Timeout aguardando conclusao do commit job {job_id} no PAN-OS.")


def verify_both_tunnels(fg_host: str, fg_token: str, pa_host: str, pa_key: str, tunnel_name: str) -> bool:
    fg_resp = requests.get(
        f"https://{fg_host}/api/v2/monitor/vpn/ipsec",
        headers={"Authorization": f"Bearer {fg_token}"},
        timeout=10,
    )
    fg_resp.raise_for_status()
    fg_up = any(
        tun.get("name") == tunnel_name and any(p.get("status") == "up" for p in tun.get("proxyid", []))
        for tun in fg_resp.json().get("results", [])
    )

    pa_resp = requests.get(
        f"https://{pa_host}/api/",
        params={"type": "op", "cmd": f"<show><vpn><ipsec-sa><tunnel>{tunnel_name}</tunnel></ipsec-sa></vpn></show>", "key": pa_key},
        timeout=10,
    )
    pa_resp.raise_for_status()
    pa_root = _parse_panos_xml(pa_resp.text)
    pa_up = pa_root.find(".//entries/entry") is not None
    return fg_up and pa_up


def main() -> None:
    cid = uuid.uuid4().hex[:8]
    webhook_url = os.getenv("ALERT_WEBHOOK_URL", "")
    validate_vpn_spec(VPN_SPEC)

    fg_host = os.getenv("FORTIGATE_HOST", "")
    fg_token = os.getenv("FORTIGATE_API_TOKEN", "")
    pa_host = os.getenv("PALOALTO_HOST", "")
    pa_key = os.getenv("PALOALTO_API_KEY", "")
    psk = os.getenv("VPN_PSK", "")

    if not all([fg_host, fg_token, pa_host, pa_key, psk]):
        print("Variaveis de ambiente nao definidas; executada apenas pre-validacao da especificacao.")
        print("Rede de tunel validada:", VPN_SPEC["tunnel_cidr"])
        return

    created_fg: list[tuple[str, str]] = []
    try:
        created_fg = configure_fortigate(fg_host, fg_token, psk, VPN_SPEC)
        configure_paloalto_and_commit(pa_host, pa_key, VPN_SPEC)

        time.sleep(10)
        if not verify_both_tunnels(fg_host, fg_token, pa_host, pa_key, VPN_SPEC["tunnel_name"]):
            raise RuntimeError("SA IPSec nao confirmada nos dois firewalls dentro da janela esperada.")

        send_alert("INFO", cid, f"VPN {VPN_SPEC['tunnel_name']} provisionada e validada.", webhook_url)
    except Exception as exc:
        if created_fg:
            rollback_fortigate(fg_host, fg_token, created_fg)
        send_alert("ERROR", cid, f"Falha no provisionamento da VPN (rollback seletivo acionado): {exc}", webhook_url)
        raise


if __name__ == "__main__":
    main()
