"""Appointment messages: a failing channel is logged as ERROR (so it is emailed) and never raises."""
from unittest.mock import patch

import pytest

from notifications import citas_notify

DATOS = dict(
    email="ana@example.cl", telefono="+56 9 1234 5678",
    nombre="Ana Pérez", servicio="Podología", fecha="01/01/2027", hora="10:00",
)
CASOS = [
    (citas_notify.send_welcome, {}, "notifications.mailer.send_confirmation", "Welcome"),
    (citas_notify.send_confirmacion_request, {"token": "tok"},
     "notifications.citas_notify._email_confirm_request", "Confirmation-request"),
]


@pytest.mark.parametrize("enviar,extra,email_fn,nombre", CASOS)
def test_sends_both_channels(enviar, extra, email_fn, nombre, caplog):
    with patch(email_fn) as email, patch("notifications.citas_notify.send_text") as wa:
        enviar(**DATOS, **extra)
    assert email.call_args.kwargs["to_email"] == "ana@example.cl"
    assert wa.call_args.args[0] == "56912345678"
    assert caplog.records == []


@pytest.mark.parametrize("enviar,extra,email_fn,nombre", CASOS)
def test_failures_are_logged_as_errors(enviar, extra, email_fn, nombre, caplog):
    with patch(email_fn, side_effect=OSError("smtp")), \
         patch("notifications.citas_notify.send_text", side_effect=OSError("wa")):
        enviar(**DATOS, **extra)  # must not raise: the booking is already saved
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("ERROR", f"{nombre} email failed: smtp"),
        ("ERROR", f"{nombre} WhatsApp failed: wa"),
    ]
