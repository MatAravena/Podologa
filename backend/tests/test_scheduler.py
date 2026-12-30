"""
Tests for the daily scheduler jobs:
  - _send_confirmaciones: 48h request + 24h follow-up, skip cancelled/answered
  - _send_reminders: next-day reminders for confirmed citas only

Both jobs open their own SessionLocal(); we point it at the shared in-memory
test DB and mock the actual senders.
"""
from datetime import date, time, timedelta
from unittest.mock import patch

import pytest

import scheduler
from models import Cita, EstadoCita, Paciente, Servicio
from tests.conftest import TestingSessionLocal


@pytest.fixture()
def servicio(db):
    s = Servicio(nombre="Podología", descripcion=None, duracion=60, precio=30000)
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


@pytest.fixture()
def paciente(db):
    p = Paciente(nombre="Ana Pérez", email="ana@example.cl", telefono="+56912345678")
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def _cita(db, servicio, paciente, *, dias, estado=EstadoCita.PENDIENTE, **kw):
    c = Cita(
        fecha=date.today() + timedelta(days=dias),
        hora=time(10, 0),
        duracion=60,
        estado=estado,
        paciente_id=paciente.id,
        servicio_id=servicio.id,
        **kw,
    )
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


class TestSendConfirmaciones:
    def test_sends_48h_request_and_sets_flag(self, db, servicio, paciente):
        cita = _cita(db, servicio, paciente, dias=2)  # 48h out

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_confirmacion_request") as send:
            scheduler._send_confirmaciones()

        send.assert_called_once()
        db.expire_all()
        refreshed = db.query(Cita).filter(Cita.id == cita.id).first()
        assert refreshed.confirmacion_48h_enviada is True
        assert refreshed.confirm_token  # generated on demand

    @pytest.mark.parametrize("estado", [EstadoCita.CANCELADA, EstadoCita.COMPLETADA])
    def test_skips_closed(self, db, servicio, paciente, estado):
        _cita(db, servicio, paciente, dias=2, estado=estado)

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_confirmacion_request") as send:
            scheduler._send_confirmaciones()

        send.assert_not_called()

    def test_skips_already_answered(self, db, servicio, paciente):
        _cita(db, servicio, paciente, dias=2, paciente_confirmo=True)

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_confirmacion_request") as send:
            scheduler._send_confirmaciones()

        send.assert_not_called()

    def test_24h_followup_only_after_48h_sent(self, db, servicio, paciente):
        # 24h out but 48h request never went out → no follow-up
        _cita(db, servicio, paciente, dias=1, confirmacion_48h_enviada=False)

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_confirmacion_request") as send:
            scheduler._send_confirmaciones()

        send.assert_not_called()

    def test_24h_followup_sent_when_48h_already_sent(self, db, servicio, paciente):
        cita = _cita(db, servicio, paciente, dias=1, confirmacion_48h_enviada=True)

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_confirmacion_request") as send:
            scheduler._send_confirmaciones()

        send.assert_called_once()
        db.expire_all()
        refreshed = db.query(Cita).filter(Cita.id == cita.id).first()
        assert refreshed.confirmacion_24h_enviada is True


class TestSendReminders:
    def test_reminds_confirmed_cita_tomorrow(self, db, servicio, paciente):
        _cita(db, servicio, paciente, dias=1, estado=EstadoCita.CONFIRMADA)

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_text") as wa, \
             patch.object(scheduler, "send_reminder") as email:
            scheduler._send_reminders()

        wa.assert_called_once()
        email.assert_called_once()

    def test_does_not_remind_unconfirmed(self, db, servicio, paciente):
        _cita(db, servicio, paciente, dias=1, estado=EstadoCita.PENDIENTE)

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_text") as wa, \
             patch.object(scheduler, "send_reminder") as email:
            scheduler._send_reminders()

        wa.assert_not_called()
        email.assert_not_called()


class TestReminderFailures:
    def test_failed_reminders_are_logged_as_errors(self, db, servicio, paciente, caplog):
        """ERROR is what triggers the email to the developer."""
        _cita(db, servicio, paciente, dias=1, estado=EstadoCita.CONFIRMADA)
        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "send_text", side_effect=OSError("wa")), \
             patch.object(scheduler, "send_reminder", side_effect=OSError("smtp")):
            scheduler._send_reminders()
        errors = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
        assert any("WhatsApp reminder failed" in e for e in errors)
        assert any("Email reminder failed" in e for e in errors)


class TestReconciliarCalendar:
    def _run(self, create_event, configured=True):
        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "calendar_configured", return_value=configured), \
             patch("routers.citas.calendar_service") as cal:
            cal.find_event.return_value = None
            cal.create_event.side_effect = create_event
            scheduler._reconciliar_calendar()
        return cal.create_event

    def test_retries_only_future_unsynced_active_citas(self, db, servicio, paciente):
        pendiente = _cita(db, servicio, paciente, dias=3)
        _cita(db, servicio, paciente, dias=-2)
        _cita(db, servicio, paciente, dias=3, estado=EstadoCita.CANCELADA)
        _cita(db, servicio, paciente, dias=3, google_event_id="evt-old")

        create = self._run(["evt-new"])

        create.assert_called_once()
        db.refresh(pendiente)
        assert pendiente.google_event_id == "evt-new"

    def test_one_failure_does_not_stop_the_rest(self, db, servicio, paciente, caplog):
        falla = _cita(db, servicio, paciente, dias=3)
        explota = _cita(db, servicio, paciente, dias=4)
        ok = _cita(db, servicio, paciente, dias=5)

        self._run([None, RuntimeError("boom"), "evt-ok"])

        for c in (falla, explota, ok):
            db.refresh(c)
        assert falla.google_event_id is None
        assert explota.google_event_id is None
        assert ok.google_event_id == "evt-ok"
        assert f"cita {falla.id}" in caplog.text
        assert f"cita {explota.id}" in caplog.text

    def test_does_nothing_when_not_configured(self, db, servicio, paciente):
        _cita(db, servicio, paciente, dias=3)
        self._run([], configured=False).assert_not_called()

    def test_retries_failed_cancellations_and_reschedules(self, db, servicio, paciente):
        cancelada = _cita(db, servicio, paciente, dias=3, estado=EstadoCita.CANCELADA, google_event_id="evt-c")
        movida = _cita(db, servicio, paciente, dias=4, google_event_id="evt-m", calendar_pendiente=True)

        with patch.object(scheduler, "SessionLocal", TestingSessionLocal), \
             patch.object(scheduler, "calendar_configured", return_value=True), \
             patch("routers.citas.calendar_service") as cal:
            scheduler._reconciliar_calendar()
            cal.delete_event.assert_called_once_with("evt-c")
            assert cal.update_event.call_args.args == ("evt-m",)

        db.refresh(cancelada)
        db.refresh(movida)
        assert cancelada.google_event_id is None
        assert movida.calendar_pendiente is False
