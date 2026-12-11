"""
Exemplo conceitual de automacao multi-vendor (FortiGate REST API + Palo Alto XML API)
para provisionamento e validacao de VPN IPSec com rede de tunel 169.255.1.0/30.
"""

import ipaddress
import os
import time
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
    fg_ip = ipaddress.ip_address(spec["fortigate_tunnel_ip"])
    pa_ip = ipaddress.ip_address(spec["paloalto_tunnel_ip"])

    if tunnel_net.prefixlen != 30:
        raise ValueError("A rede do tunel deve ser /30.")
    if fg_ip not in tunnel_net or pa_ip not in tunnel_net or fg_ip == pa_ip:
        raise ValueError("Os IPs das extremidades devem ser distintos e pertencer a rede do tunel.")

    fg_lan = ipaddress.ip_network(spec["fortigate_lan"], strict=True)
    pa_lan = ipaddress.ip_network(spec["paloalto_lan"], strict=True)
    if fg_lan.overlaps(pa_lan):
        raise ValueError("As redes locais nao podem se sobrepor.")


def send_alert(level: str, message: str, webhook_url: str = "") -> None:
    print(f"[{level}] {message}")
    if webhook_url:
        try:
            requests.post(webhook_url, json={"text": f"[{level}] {message}"}, timeout=5)
        except requests.RequestException as exc:
            print(f"[WARNING] Falha ao enviar webhook: {exc}")


def configure_fortigate(fg_host: str, token: str, psk: str, spec: dict) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    base_url = f"https://{fg_host}/api/v2/cmdb"

    phase1 = {
        "name": spec["tunnel_name"],
        "interface": "wan1",
        "ike-version": str(spec["ike_version"]),
        "proposal": f"{spec['encryption']}-{spec['hash']}",
        "dhgrp": str(spec["dh_group"]),
        "remote-gw": spec["paloalto_wan"],
        "psksecret": psk,
        "dpd": "on-idle",
    }
    resp = requests.post(
        f"{base_url}/vpn.ipsec/phase1-interface",
        headers=headers,
        json=phase1,
        timeout=10,
    )
    resp.raise_for_status()


def configure_paloalto_and_commit(pa_host: str, api_key: str, psk: str, spec: dict) -> str:
    endpoint = f"https://{pa_host}/api/"
    xpath = f"/config/devices/entry[@name='localhost.localdomain']/network/tunnel/ipsec/entry[@name='{spec['tunnel_name']}']"
    element = (
        f"<auto-key><ike-gateway><entry name='GW-MATRIZ'/></ike-gateway>"
        f"<ipsec-crypto-profile>IPSEC-AES256-SHA256</ipsec-crypto-profile></auto-key>"
        f"<tunnel-interface>tunnel.1</tunnel-interface>"
    )
    resp = requests.post(
        endpoint,
        data={"type": "config", "action": "set", "key": api_key, "xpath": xpath, "element": element},
        timeout=10,
    )
    resp.raise_for_status()

    commit_resp = requests.post(
        endpoint,
        data={"type": "commit", "cmd": "<commit></commit>", "key": api_key},
        timeout=15,
    )
    commit_resp.raise_for_status()
    root = ET.fromstring(commit_resp.text)
    return root.attrib.get("status", "unknown")


def verify_fortigate_tunnel(fg_host: str, token: str, tunnel_name: str) -> bool:
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.get(
        f"https://{fg_host}/api/v2/monitor/vpn/ipsec",
        headers=headers,
        timeout=10,
    )
    resp.raise_for_status()
    tunnels = resp.json().get("results", [])
    for tun in tunnels:
        if tun.get("name") == tunnel_name:
            return any(p.get("status") == "up" for p in tun.get("proxyid", []))
    return False


def main() -> None:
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

    try:
        configure_fortigate(fg_host, fg_token, psk, VPN_SPEC)
        commit_status = configure_paloalto_and_commit(pa_host, pa_key, psk, VPN_SPEC)
        if commit_status != "success":
            raise RuntimeError(f"Commit no Palo Alto retornou status '{commit_status}'.")

        time.sleep(10)
        if not verify_fortigate_tunnel(fg_host, fg_token, VPN_SPEC["tunnel_name"]):
            raise RuntimeError("Tunel IPSec nao subiu dentro da janela esperada.")

        send_alert("INFO", f"VPN {VPN_SPEC['tunnel_name']} provisionada e validada.", webhook_url)
    except Exception as exc:
        send_alert("ERROR", f"Falha no provisionamento da VPN: {exc}", webhook_url)
        raise


if __name__ == "__main__":
    main()
