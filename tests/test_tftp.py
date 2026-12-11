import socket
import struct
import threading

import pytest

from src.tftp_client import (
    TFTP_OP_ACK,
    TFTP_OP_DATA,
    TFTP_OP_ERROR,
    TFTP_OP_WRQ,
    TftpUploadError,
    upload_file_tftp,
)


def _start_mock_tftp_server(fail_with_error: bool = False, drop_first_data_ack: bool = False):
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(4.0)
    port = srv.getsockname()[1]
    received = {"filename": "", "data": bytearray(), "attempts": 0}

    def run():
        try:
            pkt, client_addr = srv.recvfrom(1024)
            op = struct.unpack("!H", pkt[:2])[0]
            assert op == TFTP_OP_WRQ
            parts = pkt[2:].split(b"\x00")
            received["filename"] = parts[0].decode("ascii")

            if fail_with_error:
                err = struct.pack("!HH", TFTP_OP_ERROR, 2) + b"Acesso negado\x00"
                srv.sendto(err, client_addr)
                return

            # Novo socket simulando TID efemero do servidor TFTP
            tid_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            tid_sock.bind(("127.0.0.1", 0))
            tid_sock.settimeout(4.0)
            try:
                tid_sock.sendto(struct.pack("!HH", TFTP_OP_ACK, 0), client_addr)

                dropped_once = False
                seen_blocks = set()
                while True:
                    pkt, c_addr = tid_sock.recvfrom(1024)
                    op, block = struct.unpack("!HH", pkt[:4])
                    assert op == TFTP_OP_DATA
                    received["attempts"] += 1
                    chunk = pkt[4:]
                    if drop_first_data_ack and block == 1 and not dropped_once:
                        dropped_once = True
                        continue
                    if block not in seen_blocks:
                        seen_blocks.add(block)
                        received["data"].extend(chunk)
                    tid_sock.sendto(struct.pack("!HH", TFTP_OP_ACK, block), c_addr)
                    if len(chunk) < 512:
                        break
            finally:
                tid_sock.close()
        finally:
            srv.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return port, received, thread


def test_upload_file_tftp_multiblock(tmp_path):
    backup = tmp_path / "SWITCH_AUTOMACAO_test.cfg"
    payload = b"hostname SWITCH_AUTOMACAO\n" * 60
    backup.write_bytes(payload)

    port, received, thread = _start_mock_tftp_server()
    sent_bytes = upload_file_tftp(backup, "127.0.0.1", port=port)
    thread.join(timeout=4.0)

    assert sent_bytes == len(payload)
    assert received["filename"] == "SWITCH_AUTOMACAO_test.cfg"
    assert bytes(received["data"]) == payload


def test_upload_file_tftp_erro_servidor(tmp_path):
    backup = tmp_path / "SWITCH_AUTOMACAO_err.cfg"
    backup.write_text("hostname SWITCH_AUTOMACAO\n", encoding="utf-8")

    port, _, thread = _start_mock_tftp_server(fail_with_error=True)
    with pytest.raises(TftpUploadError, match="Acesso negado"):
        upload_file_tftp(backup, "127.0.0.1", port=port)
    thread.join(timeout=4.0)


def test_upload_file_tftp_retransmite_apos_timeout(tmp_path):
    backup = tmp_path / "SWITCH_AUTOMACAO_retry.cfg"
    payload = b"hostname SWITCH_AUTOMACAO\n"
    backup.write_bytes(payload)

    port, received, thread = _start_mock_tftp_server(drop_first_data_ack=True)
    sent_bytes = upload_file_tftp(backup, "127.0.0.1", port=port, timeout=0.3, max_retries=2)
    thread.join(timeout=4.0)

    assert sent_bytes == len(payload)
    assert received["attempts"] == 2
    assert bytes(received["data"]) == payload


def test_upload_file_tftp_rejeita_vazio_e_nao_ascii(tmp_path):
    empty = tmp_path / "vazio.cfg"
    empty.write_bytes(b"")
    with pytest.raises(TftpUploadError, match="vazio"):
        upload_file_tftp(empty, "127.0.0.1")

    non_ascii = tmp_path / "cfg.cfg"
    non_ascii.write_text("hostname SWITCH\n", encoding="utf-8")
    with pytest.raises(TftpUploadError, match="ASCII"):
        upload_file_tftp(non_ascii, "127.0.0.1", remote_filename="SEGURANÇA.cfg")
