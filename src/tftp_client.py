import socket
import struct
from pathlib import Path

TFTP_OP_RRQ = 1
TFTP_OP_WRQ = 2
TFTP_OP_DATA = 3
TFTP_OP_ACK = 4
TFTP_OP_ERROR = 5
BLOCK_SIZE = 512


class TftpUploadError(Exception):
    pass


def upload_file_tftp(
    local_path: Path,
    server_ip: str,
    port: int = 69,
    remote_filename: str | None = None,
    timeout: float = 5.0,
) -> int:
    """Envia um arquivo local para um servidor TFTP (RFC 1350 WRQ, modo octet)."""
    if not local_path.is_file():
        raise TftpUploadError(f"Arquivo de backup nao encontrado: {local_path}")

    host = server_ip.strip()
    if not host:
        raise TftpUploadError("Informe o IP ou hostname do servidor TFTP.")

    target_name = (remote_filename or local_path.name).strip()
    if not target_name:
        raise TftpUploadError("Nome do arquivo remoto nao pode ficar vazio.")

    data = local_path.read_bytes()
    wrq = (
        struct.pack("!H", TFTP_OP_WRQ)
        + target_name.encode("ascii")
        + b"\x00octet\x00"
    )

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(wrq, (host, port))
        peer_addr = _await_ack(sock, expected_block=0)

        offset = 0
        block_num = 1
        while True:
            chunk = data[offset : offset + BLOCK_SIZE]
            packet = struct.pack("!HH", TFTP_OP_DATA, block_num) + chunk
            sock.sendto(packet, peer_addr)
            _await_ack(sock, expected_block=block_num)

            offset += len(chunk)
            if len(chunk) < BLOCK_SIZE:
                break
            block_num = (block_num + 1) % 65536

        return len(data)
    except OSError as exc:
        raise TftpUploadError(f"Erro de rede TFTP ao enviar para {host}:{port}: {exc}") from exc
    finally:
        sock.close()


def _await_ack(sock: socket.socket, expected_block: int) -> tuple[str, int]:
    resp, addr = sock.recvfrom(1024)
    if len(resp) < 4:
        raise TftpUploadError("Resposta TFTP invalida do servidor.")

    opcode = struct.unpack("!H", resp[:2])[0]
    if opcode == TFTP_OP_ERROR:
        err_code = struct.unpack("!H", resp[2:4])[0]
        err_msg = resp[4:].split(b"\x00", 1)[0].decode(errors="ignore")
        raise TftpUploadError(f"Servidor TFTP retornou erro ({err_code}): {err_msg}")

    if opcode != TFTP_OP_ACK:
        raise TftpUploadError(f"Opcode TFTP inesperado: {opcode}")

    ack_block = struct.unpack("!H", resp[2:4])[0]
    if ack_block != expected_block:
        raise TftpUploadError(
            f"Bloco ACK incorreto: esperado {expected_block}, recebido {ack_block}"
        )
    return addr
