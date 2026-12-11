import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
BACKUPS_DIR = BASE_DIR / "backups"
LOGS_DIR = BASE_DIR / "logs"

load_dotenv(BASE_DIR / ".env")


def _parse_bool(value: str, default: bool = False) -> bool:
    clean = value.strip().lower()
    if not clean:
        return default
    return clean in {"1", "true", "yes", "sim", "on"}


@dataclass
class SwitchConfig:
    host: str
    port: int
    username: str
    password: str
    secret: str
    device_type: str = "cisco_ios"
    mgmt_vlan_id: int = 99
    webhook_url: str = ""
    tftp_server: str = ""
    tftp_port: int = 69
    ssh_strict: bool = False
    ssh_known_hosts: str = ""

    @classmethod
    def from_env(cls) -> "SwitchConfig":
        load_dotenv(BASE_DIR / ".env", override=False)
        return cls(
            host=os.getenv("SWITCH_HOST", "192.168.139.128").strip(),
            port=int(os.getenv("SWITCH_PORT", "2222")),
            username=os.getenv("SWITCH_USER", "admin").strip(),
            password=os.getenv("SWITCH_PASSWORD", ""),
            secret=os.getenv("SWITCH_SECRET", ""),
            device_type=os.getenv("SWITCH_DEVICE_TYPE", "cisco_ios").strip(),
            mgmt_vlan_id=int(os.getenv("MGMT_VLAN_ID", "99")),
            webhook_url=os.getenv("ALERT_WEBHOOK_URL", "").strip(),
            tftp_server=os.getenv("TFTP_SERVER_IP", "").strip(),
            tftp_port=int(os.getenv("TFTP_PORT", "69")),
            ssh_strict=_parse_bool(os.getenv("SSH_STRICT_HOST_KEY", "false")),
            ssh_known_hosts=os.getenv("SSH_KNOWN_HOSTS", "").strip(),
        )

    def validate_credentials(self) -> None:
        if not self.host.strip():
            raise ValueError("IP ou host do switch não informado.")
        if not self.username.strip():
            raise ValueError("Usuário SSH do switch não informado.")
        if not self.password:
            raise ValueError(
                "Senha SSH não configurada. Preencha o campo na interface ou defina SWITCH_PASSWORD no arquivo .env."
            )
        if self.ssh_strict and self.ssh_known_hosts:
            kh_path = Path(self.ssh_known_hosts).expanduser()
            if not kh_path.is_file():
                raise ValueError(f"Arquivo known_hosts configurado não encontrado: {kh_path}")

    def to_netmiko_params(self) -> dict:
        self.validate_credentials()
        params = {
            "device_type": self.device_type,
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "password": self.password,
            "secret": self.secret or self.password,
            "conn_timeout": 10,
            "use_keys": False,
            "allow_agent": False,
            "ssh_strict": self.ssh_strict,
            "encoding": "utf-8",
        }
        if self.ssh_known_hosts:
            params["alt_host_keys"] = True
            params["alt_key_file"] = str(Path(self.ssh_known_hosts).expanduser())
        elif self.ssh_strict:
            params["system_host_keys"] = True
        return params
