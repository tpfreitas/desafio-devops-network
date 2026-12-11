"""
Script de teste de conectividade atraves do tunel IPSec (ICMP + checagem TCP opcional).
Uso:
  python docs/vpn-exemplos/test_vpn_connectivity.py --target 10.20.0.10 --source 10.10.0.10 --port 443
"""

import argparse
import os
import platform
import socket
import subprocess
import sys
import requests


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
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode == 0, output.strip()


def check_tcp_connectivity(target: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((target, port))
        return True, f"Porta TCP {port} acessivel em {target}."
    except OSError as exc:
        return False, f"Falha TCP em {target}:{port} -> {exc}"
    finally:
        sock.close()


def notify_failure(message: str, webhook_url: str = "") -> None:
    print(f"[ALERTA][ERROR] {message}")
    if webhook_url:
        try:
            requests.post(webhook_url, json={"text": f"[VPN TEST ERROR] {message}"}, timeout=5)
        except requests.RequestException as exc:
            print(f"[ALERTA][WARNING] Nao foi possivel enviar webhook: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Teste de conectividade fim a fim da VPN IPSec.")
    parser.add_argument("--target", required=True, help="IP de destino na rede remota (ex: 10.20.0.10)")
    parser.add_argument("--source", default="", help="IP de origem local para forcar saida pela rede da VPN")
    parser.add_argument("--port", type=int, default=0, help="Porta TCP opcional para testar servico (ex: 443)")
    parser.add_argument("--count", type=int, default=4, help="Quantidade de pacotes ICMP")
    args = parser.parse_args()

    webhook_url = os.getenv("ALERT_WEBHOOK_URL", "")
    icmp_ok, icmp_out = ping_host(args.target, source=args.source, count=args.count)
    print(icmp_out)

    if not icmp_ok:
        notify_failure(f"Sem resposta ICMP para {args.target} atraves do tunel VPN.", webhook_url)
        return 1

    if args.port:
        tcp_ok, tcp_msg = check_tcp_connectivity(args.target, args.port)
        print(tcp_msg)
        if not tcp_ok:
            notify_failure(tcp_msg, webhook_url)
            return 1

    print(f"[OK] Conectividade via tunel VPN validada para {args.target}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
