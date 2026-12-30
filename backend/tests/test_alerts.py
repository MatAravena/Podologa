import logging
from unittest.mock import patch

import pytest
from fastapi import BackgroundTasks, FastAPI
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


def test_background_task_error_is_emailed_after_the_answer(sent):
    app = FastAPI()
    app.add_middleware(alerts.ErrorAlertMiddleware)

    def tarea():
        raise RuntimeError("falló después de responder")

    @app.post("/x")
    def ok(tasks: BackgroundTasks):
        tasks.add_task(tarea)
        return {"ok": True}

    resp = TestClient(app, raise_server_exceptions=False).post("/x")

    assert resp.json() == {"ok": True}  # the visitor's answer is untouched
    assert len(sent) == 1 and "falló después de responder" in sent[0][1]
    # The original error goes on; answering a second time would raise a different one.
    with pytest.raises(RuntimeError, match="falló después de responder"):
        TestClient(app).post("/x")


def test_expected_http_errors_are_not_emailed(client, sent):
    assert client.get("/admin/opiniones").status_code == 401
    assert client.post("/opiniones", json={}).status_code == 422
    assert sent == []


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


def test_same_error_is_emailed_again_after_an_hour(sent, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(alerts.time, "monotonic", lambda: now[0])
    log = logging.getLogger("t.hour")
    for elapsed in (0, alerts.REPEAT_AFTER - 1, 1):
        now[0] += elapsed
        log.error("mismo error")
    assert len(sent) == 2


def test_redact_path_hides_only_tokens():
    assert alerts.redact_path("/confirmar/" + "a" * 43 + "?x=1") == "/confirmar/[token]"
    assert alerts.redact_path("/admin/disponibilidad/bloques/12") == "/admin/disponibilidad/bloques/12"


def test_falls_back_to_smtp_without_resend(monkeypatch):
    calls = []
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "DEV_ALERT_EMAIL", "dev@test.cl")
    monkeypatch.setattr(alerts, "_send_html", lambda *args: calls.append(args))
    alerts.send_alert("asunto", "cuerpo")
    assert calls[0][:2] == ("dev@test.cl", "asunto")
    assert "cuerpo" in calls[0][2]


def test_smtp_send_has_a_timeout(monkeypatch):
    """Railway drops SMTP silently: without a timeout the thread would hang."""
    from notifications import mailer
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.test")
    with patch.object(mailer.smtplib, "SMTP") as smtp:
        mailer._send_html("dev@test.cl", "asunto", "<p>x</p>", "ALERT")
    assert smtp.call_args.kwargs["timeout"] > 0
    smtp.return_value.__enter__.return_value.sendmail.assert_called_once()


@pytest.fixture()
def root_handlers():
    """Restore the root logger after tests that configure it."""
    root = logging.getLogger()
    before = root.handlers[:]
    yield root
    root.handlers[:] = before


def _alert_handlers(root):
    return [h for h in root.handlers if isinstance(h, alerts.EmailAlertHandler)]


def test_setup_installs_one_handler_when_an_address_is_set(root_handlers, monkeypatch):
    monkeypatch.setattr(settings, "DEV_ALERT_EMAIL", "dev@test.cl")
    alerts.setup_alerts()
    alerts.setup_alerts()
    assert len(_alert_handlers(root_handlers)) == 1


def test_setup_without_address_only_warns(root_handlers, monkeypatch, caplog):
    monkeypatch.setattr(settings, "DEV_ALERT_EMAIL", "")
    alerts.setup_alerts()
    assert _alert_handlers(root_handlers) == []
    assert "DEV_ALERT_EMAIL is empty" in caplog.text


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


def test_browser_reports_are_rate_limited(client, sent):
    codes = [
        client.post("/errores", json={"accion": "x"}, headers={"X-Forwarded-For": "10.9.9.9"}).status_code
        for _ in range(21)
    ]
    assert codes == [204] * 20 + [429]


def test_500_is_readable_by_the_browser(client, sent, monkeypatch):
    """Without the CORS header the browser hides the 500 and only sees a network error."""
    from database import get_db
    from main import app

    def db_down():
        raise RuntimeError("db caída")

    monkeypatch.setitem(app.dependency_overrides, get_db, db_down)
    resp = client.get("/opiniones", headers={"Origin": "http://localhost:4200"})

    assert resp.status_code == 500
    assert resp.headers["access-control-allow-origin"] == "http://localhost:4200"
    assert "GET /opiniones failed: RuntimeError" in sent[0][0]
