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
    max_retries: int = 2,
) -> int:
    """Envia um arquivo local para um servidor TFTP (RFC 1350 WRQ, modo octet)."""
    if not local_path.is_file():
        raise TftpUploadError(f"Arquivo de backup não encontrado: {local_path}")

    host = server_ip.strip()
    if not host:
        raise TftpUploadError("Informe o IP ou hostname do servidor TFTP.")

    target_name = (remote_filename or local_path.name).strip()
    if not target_name:
        raise TftpUploadError("Nome do arquivo remoto não pode ficar vazio.")

    try:
        encoded_name = target_name.encode("ascii")
    except UnicodeEncodeError as exc:
        raise TftpUploadError(
            f"O nome de arquivo remoto '{target_name}' deve conter apenas caracteres ASCII para TFTP."
        ) from exc

    data = local_path.read_bytes()
    if not data:
        raise TftpUploadError("O arquivo de backup está vazio e não será enviado ao TFTP.")

    wrq = struct.pack("!H", TFTP_OP_WRQ) + encoded_name + b"\x00octet\x00"

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        peer_addr = _send_and_await_ack(
            sock,
            packet=wrq,
            dest_addr=(host, port),
            expected_block=0,
            expected_peer=None,
            max_retries=max_retries,
        )

        offset = 0
        block_num = 1
        while True:
            chunk = data[offset : offset + BLOCK_SIZE]
            packet = struct.pack("!HH", TFTP_OP_DATA, block_num) + chunk
            _send_and_await_ack(
                sock,
                packet=packet,
                dest_addr=peer_addr,
                expected_block=block_num,
                expected_peer=peer_addr,
                max_retries=max_retries,
            )

            offset += len(chunk)
            if len(chunk) < BLOCK_SIZE:
                break
            block_num = (block_num + 1) % 65536

        return len(data)
    except OSError as exc:
        raise TftpUploadError(f"Erro de rede TFTP ao enviar para {host}:{port}: {exc}") from exc
    finally:
        sock.close()


def _send_and_await_ack(
    sock: socket.socket,
    packet: bytes,
    dest_addr: tuple[str, int],
    expected_block: int,
    expected_peer: tuple[str, int] | None,
    max_retries: int,
) -> tuple[str, int]:
    last_timeout: Exception | None = None
    for _ in range(max_retries + 1):
        sock.sendto(packet, dest_addr)
        try:
            return _await_ack(sock, expected_block=expected_block, expected_peer=expected_peer)
        except TimeoutError as exc:
            last_timeout = exc
    raise TftpUploadError(
        f"Timeout TFTP aguardando ACK do bloco {expected_block} após {max_retries + 1} tentativa(s)."
    ) from last_timeout


def _await_ack(
    sock: socket.socket,
    expected_block: int,
    expected_peer: tuple[str, int] | None = None,
) -> tuple[str, int]:
    while True:
        resp, addr = sock.recvfrom(1024)
        if expected_peer is not None and addr != expected_peer:
            continue

        if len(resp) < 4:
            raise TftpUploadError("Resposta TFTP inválida do servidor.")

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
