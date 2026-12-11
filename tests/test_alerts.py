import json
from src import alerts


def test_notify_event_registra_log_e_jsonl(tmp_path, monkeypatch):
    events_file = tmp_path / "eventos.jsonl"
    monkeypatch.setattr(alerts, "EVENTS_FILE", events_file)

    ev = alerts.notify_event(
        "INFO",
        "teste_unitario",
        "Mensagem de teste",
        details={"vlan_id": 10},
        correlation_id="abc12345",
    )

    assert ev["level"] == "INFO"
    assert ev["action"] == "teste_unitario"
    assert ev["correlation_id"] == "abc12345"
    assert ev["webhook_sent"] is False

    stored = alerts.read_recent_events(limit=10, events_path=events_file)
    assert len(stored) == 1
    assert stored[0]["message"] == "Mensagem de teste"
    assert json.loads(events_file.read_text(encoding="utf-8").strip())["details"]["vlan_id"] == 10


def test_notify_event_webhook_sucesso(tmp_path, monkeypatch):
    events_file = tmp_path / "eventos.jsonl"
    monkeypatch.setattr(alerts, "EVENTS_FILE", events_file)

    class FakeResponse:
        status_code = 204

        def raise_for_status(self):
            return None

    captured = {}

    def fake_post(url, json, timeout):
        captured["url"] = url
        captured["json"] = json
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(alerts.requests, "post", fake_post)

    ev = alerts.notify_event(
        "WARNING",
        "alerta_teste",
        "Algo mudou",
        webhook_url="https://example.local/webhook/SEGREDO",
    )

    assert ev["webhook_sent"] is True
    assert captured["url"] == "https://example.local/webhook/SEGREDO"
    assert "[WARNING] alerta_teste: Algo mudou" in captured["json"]["text"]


def test_notify_event_webhook_falha_nao_expoe_token(tmp_path, monkeypatch):
    events_file = tmp_path / "eventos.jsonl"
    monkeypatch.setattr(alerts, "EVENTS_FILE", events_file)

    secret_url = "https://discord.com/api/webhooks/12345/SUPER_SECRET_TOKEN"

    def fake_post(url, json, timeout):
        raise alerts.requests.ConnectionError(f"Connection failed for {url}")

    monkeypatch.setattr(alerts.requests, "post", fake_post)

    ev = alerts.notify_event("ERROR", "falha_teste", "Erro simulado", webhook_url=secret_url)
    assert ev["webhook_sent"] is False
    assert "SUPER_SECRET_TOKEN" not in ev["webhook_info"]
    assert "discord.com" in ev["webhook_info"]
