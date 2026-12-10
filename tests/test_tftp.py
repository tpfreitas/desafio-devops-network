import socket
import struct
import threading

import pytest

from src.tftp_client import TFTP_OP_ACK, TFTP_OP_DATA, TFTP_OP_ERROR, TFTP_OP_WRQ, TftpUploadError, upload_file_tftp


def _start_mock_tftp_server(fail_with_error: bool = False):
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    srv.settimeout(3.0)
    port = srv.getsockname()[1]
    received = {"filename": "", "data": bytearray()}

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

            srv.sendto(struct.pack("!HH", TFTP_OP_ACK, 0), client_addr)

            while True:
                pkt, client_addr = srv.recvfrom(1024)
                op, block = struct.unpack("!HH", pkt[:4])
                assert op == TFTP_OP_DATA
                chunk = pkt[4:]
                received["data"].extend(chunk)
                srv.sendto(struct.pack("!HH", TFTP_OP_ACK, block), client_addr)
                if len(chunk) < 512:
                    break
        finally:
            srv.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return port, received, thread


def test_upload_file_tftp_multiblock(tmp_path):
    backup = tmp_path / "SW-LAB-01_test.cfg"
    payload = b"hostname SW-LAB-01\n" * 60  # > 512 bytes para testar mais de 1 bloco
    backup.write_bytes(payload)

    port, received, thread = _start_mock_tftp_server()
    sent_bytes = upload_file_tftp(backup, "127.0.0.1", port=port)
    thread.join(timeout=3.0)

    assert sent_bytes == len(payload)
    assert received["filename"] == "SW-LAB-01_test.cfg"
    assert bytes(received["data"]) == payload


def test_upload_file_tftp_erro_servidor(tmp_path):
    backup = tmp_path / "SW-LAB-01_err.cfg"
    backup.write_text("hostname SW-LAB-01\n", encoding="utf-8")

    port, _, thread = _start_mock_tftp_server(fail_with_error=True)
    with pytest.raises(TftpUploadError, match="Acesso negado"):
        upload_file_tftp(backup, "127.0.0.1", port=port)
    thread.join(timeout=3.0)
