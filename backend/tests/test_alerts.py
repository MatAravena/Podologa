import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import alerts
from config import settings


@pytest.fixture()
def sent(monkeypatch):
    """Collect alerts instead of emailing them; run the sending thread inline."""
    out = []

    class InlineThread:
        def __init__(self, target, args, daemon):
            self.start = lambda: target(*args)

    monkeypatch.setattr(alerts.threading, "Thread", InlineThread)
    monkeypatch.setattr(alerts, "send_alert", lambda subject, body: out.append((subject, body)))
    handler = alerts.EmailAlertHandler()
    logging.getLogger().addHandler(handler)
    yield out
    logging.getLogger().removeHandler(handler)


def test_unhandled_error_is_emailed_with_traceback_and_answers_500(sent):
    app = FastAPI()
    app.add_middleware(alerts.ErrorAlertMiddleware)

    @app.post("/citas/{token}")
    def boom(token: str):
        raise ValueError("algo falló con ana@test.cl")

    secret = "x" * 43
    resp = TestClient(app).post(f"/citas/{secret}")

    assert resp.status_code == 500
    assert "algo falló" not in resp.text
    [(subject, body)] = sent
    assert "POST /citas/[token] failed: ValueError" in subject
    assert "Traceback" in body and "algo falló" in body
    assert secret not in body and "ana@test.cl" not in body


def test_repeated_errors_send_one_email_and_warnings_none(sent):
    log = logging.getLogger("t.repeat")
    for _ in range(5):
        log.error("mismo error")
    log.warning("leve")
    assert len(sent) == 1


def test_flood_is_capped_per_logger(sent):
    for i in range(30):
        logging.getLogger("t.flood").error("error %s", i)
    logging.getLogger("t.other").error("importante")
    assert len(sent) == alerts.MAX_PER_HOUR + 1


def test_redacts_patient_data_and_tokens():
    text = alerts._redact(
        "DETAIL:  Key (telefono)=(+56911112222)\n"
        "'input': 'nota privada'\n"
        "https://graph.facebook.com/x?access_token=SECRETO&y=1"
    )
    for private in ("56911112222", "nota privada", "SECRETO"):
        assert private not in text


def test_failed_sending_does_not_raise_or_loop(sent, monkeypatch):
    def fail(subject, body):
        sent.append(subject)
        raise OSError("sin red")

    monkeypatch.setattr(alerts, "send_alert", fail)
    logging.getLogger("t.fail").error("x")
    assert len(sent) == 1


def test_uses_resend_when_configured(monkeypatch):
    calls = []

    class Ok:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(settings, "RESEND_API_KEY", "k")
    monkeypatch.setattr(settings, "DEV_ALERT_EMAIL", "dev@test.cl")
    monkeypatch.setattr(alerts.httpx, "post", lambda url, **kw: calls.append((url, kw)) or Ok())
    alerts.send_alert("s", "<b>x</b>")
    url, kw = calls[0]
    assert url == "https://api.resend.com/emails"
    assert kw["json"]["to"] == ["dev@test.cl"]
    assert "&lt;b&gt;" in kw["json"]["html"]


def test_browser_report_is_emailed(client, sent):
    resp = client.post("/errores", json={
        "accion": "GET /admin/opiniones", "estado": 404, "detalle": "Not Found",
        "pagina": "/mi-historial/" + "t" * 43,
    })
    assert resp.status_code == 204
    [(subject, body)] = sent
    assert "GET /admin/opiniones (estado 404)" in subject
    assert "Not Found" in body and "t" * 43 not in body


def test_browser_report_rejects_oversized_text(client):
    assert client.post("/errores", json={"accion": "x" * 301}).status_code == 422


def test_500_is_readable_by_the_browser():
    """The alert middleware must stay inside CORS, or the browser only sees a network error."""
    from main import app
    names = [m.cls.__name__ for m in app.user_middleware]
    assert names.index("CORSMiddleware") < names.index("ErrorAlertMiddleware")
