"""
EXEMPLO DE REFERENCIA (NAO HOMOLOGADO EM LABORATORIO REAL).
Script de teste de conectividade atraves do tunel IPSec (ICMP com checagem de 0% de perda + TCP com IP de origem).
Uso:
  python docs/vpn-exemplos/test_vpn_connectivity.py --target 10.20.0.10 --source 10.10.0.10 --port 443
"""

import argparse
import os
import platform
import re
import socket
import subprocess
import sys
import requests


def parse_ping_packet_loss(output: str) -> float | None:
    match = re.search(r"(\d+(?:\.\d+)?)%\s+packet\s+loss", output, flags=re.IGNORECASE)
    if match:
        return float(match.group(1))
    return None


def ping_host(target: str, source: str = "", count: int = 4, timeout: int = 2) -> tuple[bool, str]:
    system = platform.system().lower()
    if system == "darwin":
        cmd = ["ping", "-c", str(count), "-W", str(timeout * 1000)]
        if source:
            cmd.extend(["-S", source])
    else:
        cmd = ["ping", "-c", str(count), "-W", str(timeout)]
        if source:
            cmd.extend(["-I", source])
    cmd.append(target)

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    loss = parse_ping_packet_loss(output)
    ok = proc.returncode == 0 and (loss is None or loss == 0.0)
    return ok, output


def check_tcp_connectivity(
    target: str,
    port: int,
    source: str = "",
    timeout: float = 3.0,
) -> tuple[bool, str]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        if source.strip():
            sock.bind((source.strip(), 0))
        sock.connect((target, port))
        return True, f"Porta TCP {port} acessivel em {target} (origem: {source or 'padrao'})."
    except OSError as exc:
        return False, f"Falha TCP em {target}:{port} (origem: {source or 'padrao'}) -> {exc}"
    finally:
        sock.close()


def notify_failure(message: str, webhook_url: str = "") -> None:
    print(f"[ALERTA][ERROR] {message}")
    if webhook_url:
        try:
            requests.post(webhook_url, json={"text": f"[VPN TEST ERROR] {message}"}, timeout=5)
        except requests.RequestException as exc:
            print(f"[ALERTA][WARNING] Falha ao enviar webhook ({type(exc).__name__}).")


def main() -> int:
    parser = argparse.ArgumentParser(description="Teste de conectividade fim a fim da VPN IPSec.")
    parser.add_argument("--target", required=True, help="IP de destino na LAN remota (ex: 10.20.0.10)")
    parser.add_argument("--source", default="", help="IP de origem na LAN local (obrigatorio para forcar seletores da VPN)")
    parser.add_argument("--port", type=int, default=0, help="Porta TCP opcional para testar servico (ex: 443)")
    parser.add_argument("--count", type=int, default=4, help="Quantidade de pacotes ICMP")
    args = parser.parse_args()

    webhook_url = os.getenv("ALERT_WEBHOOK_URL", "")
    icmp_ok, icmp_out = ping_host(args.target, source=args.source, count=args.count)
    print(icmp_out)

    if not icmp_ok:
        notify_failure(f"Falha ou perda de pacotes ICMP para {args.target} (origem: {args.source or 'padrao'}).", webhook_url)
        return 1

    if args.port:
        tcp_ok, tcp_msg = check_tcp_connectivity(args.target, args.port, source=args.source)
        print(tcp_msg)
        if not tcp_ok:
            notify_failure(tcp_msg, webhook_url)
            return 1

    print(f"[OK] Conectividade via tunel VPN validada sem perda para {args.target}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
