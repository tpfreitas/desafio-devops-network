import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
BACKUPS_DIR = BASE_DIR / "backups"
LOGS_DIR = BASE_DIR / "logs"

load_dotenv(BASE_DIR / ".env")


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

    @classmethod
    def from_env(cls) -> "SwitchConfig":
        return cls(
            host=os.getenv("SWITCH_HOST", "192.168.139.128"),
            port=int(os.getenv("SWITCH_PORT", "2222")),
            username=os.getenv("SWITCH_USER", "admin"),
            password=os.getenv("SWITCH_PASSWORD", ""),
            secret=os.getenv("SWITCH_SECRET", ""),
            device_type=os.getenv("SWITCH_DEVICE_TYPE", "cisco_ios"),
            mgmt_vlan_id=int(os.getenv("MGMT_VLAN_ID", "99")),
            webhook_url=os.getenv("ALERT_WEBHOOK_URL", "").strip(),
            tftp_server=os.getenv("TFTP_SERVER_IP", "").strip(),
            tftp_port=int(os.getenv("TFTP_PORT", "69")),
        )

    def to_netmiko_params(self) -> dict:
        return {
            "device_type": self.device_type,
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "password": self.password,
            "secret": self.secret or self.password,
            "conn_timeout": 10,
        }
