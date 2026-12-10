import json
import logging
from datetime import datetime, timezone
from pathlib import Path
import requests

from src.config import LOGS_DIR

LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / "automacao.log"
EVENTS_FILE = LOGS_DIR / "eventos.jsonl"

logger = logging.getLogger("switch_automation")
if not logger.handlers:
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)


def _send_webhook(webhook_url: str, payload: dict) -> tuple[bool, str]:
    if not webhook_url:
        return False, "Webhook nao configurado"

    text = f"[{payload['level']}] {payload['action']}: {payload['message']}"
    body = {"content": text, "text": text, **payload}

    try:
        resp = requests.post(webhook_url, json=body, timeout=5)
        resp.raise_for_status()
        return True, f"HTTP {resp.status_code}"
    except requests.RequestException as exc:
        logger.warning("Falha ao enviar alerta para webhook: %s", exc)
        return False, str(exc)


def notify_event(
    level: str,
    action: str,
    message: str,
    details: dict | None = None,
    webhook_url: str = "",
) -> dict:
    level_upper = level.upper()
    timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    log_line = f"[{action}] {message}"
    if level_upper == "ERROR":
        logger.error(log_line)
    elif level_upper == "WARNING":
        logger.warning(log_line)
    else:
        logger.info(log_line)

    event = {
        "timestamp": timestamp,
        "level": level_upper,
        "action": action,
        "message": message,
        "details": details or {},
        "webhook_sent": False,
    }

    if webhook_url:
        sent, info = _send_webhook(webhook_url, event)
        event["webhook_sent"] = sent
        event["webhook_info"] = info

    with EVENTS_FILE.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(event, ensure_ascii=False) + "\n")

    return event


def read_recent_events(limit: int = 30, events_path: Path = EVENTS_FILE) -> list[dict]:
    if not events_path.exists():
        return []

    lines = events_path.read_text(encoding="utf-8").splitlines()
    events = []
    for line in reversed(lines[-limit:]):
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events
