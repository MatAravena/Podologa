"""Tests for POST /citas and GET/PATCH /citas/{id}."""
from datetime import date, time, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy.orm import Session

from models import Cita, EstadoCita, Paciente, Promocion, Servicio


def _seed_servicio(db, nombre="Podología", duracion=60):
    s = Servicio(nombre=nombre, descripcion=None, duracion=duracion, precio="30000")
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def _future_date(days: int = 7) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


class TestCrearCita:
    def test_creates_cita_and_new_paciente(self, client, db):
        s = _seed_servicio(db)
        payload = {
            "nombre": "María",
            "apellido": "García",
            "email": "maria@test.cl",
            "telefono": "+56912345678",
            "servicio_id": s.id,
            "fecha": _future_date(),
            "hora": "10:00",
        }
        # Patch background tasks so Calendar/email don't fire
        with patch("routers.citas.send_welcome"), \
             patch("routers.citas._sync_calendar_on_create"):
            resp = client.post("/citas", json=payload)

        assert resp.status_code == 201
        body = resp.json()
        assert body["estado"] == "pendiente"

        # Paciente should exist in DB
        assert db.query(Paciente).one().nombre == "María García"

    def test_reuses_existing_paciente_by_email(self, client, db):
        s = _seed_servicio(db)
        paciente = Paciente(nombre="María García", email="maria@test.cl")
        db.add(paciente)
        db.commit()

        payload = {
            "nombre": "María",
            "apellido": "García",
            "email": "maria@test.cl",
            "telefono": "+56999999999",
            "servicio_id": s.id,
            "fecha": _future_date(),
            "hora": "11:00",
        }
        with patch("routers.citas.send_welcome"), \
             patch("routers.citas._sync_calendar_on_create"):
            resp = client.post("/citas", json=payload)

        assert resp.status_code == 201
        # Should still be only 1 paciente, not 2
        assert db.query(Paciente).count() == 1

    @pytest.mark.parametrize("guardado, esperado", [
        ("+56911112222", "+56911112222"),  # never replaced by a public booking
        (None, "+56999999999"),            # filled in when missing
    ])
    def test_booking_keeps_saved_phone(self, client, db, guardado, esperado):
        s = _seed_servicio(db)
        paciente = Paciente(nombre="Ana", email="ana@test.cl", telefono=guardado)
        db.add(paciente)
        db.commit()

        with patch("routers.citas.send_welcome") as welcome, \
             patch("routers.citas._sync_calendar_on_create"):
            resp = client.post("/citas", json={
                "nombre": "Ana", "email": "ana@test.cl", "telefono": "+56999999999",
                "servicio_id": s.id, "fecha": _future_date(), "hora": "10:00",
            })

        assert resp.status_code == 201
        db.refresh(paciente)
        assert paciente.telefono == esperado
        assert welcome.call_args.kwargs["telefono"] == esperado

    def test_response_never_exposes_patient_data(self, client, db):
        """Anyone can book with someone else's email, so the reply must not describe the patient."""
        s = _seed_servicio(db)
        db.add(Paciente(
            nombre="Nombre Privado", email="victima@test.cl", telefono="+56911112222",
            notas="NOTA PRIVADA", access_token="TOKEN-SECRETO",
        ))
        db.commit()

        with patch("routers.citas.send_welcome"), \
             patch("routers.citas._sync_calendar_on_create"):
            resp = client.post("/citas", json={
                "nombre": "Otra", "email": "victima@test.cl", "servicio_id": s.id,
                "fecha": _future_date(), "hora": "10:00",
            })

        assert resp.status_code == 201
        assert set(resp.json()) == {
            "id", "fecha", "hora", "duracion", "estado", "precio_final", "servicio",
        }
        for privado in ("Nombre Privado", "victima@test.cl", "+56911112222", "NOTA PRIVADA", "TOKEN-SECRETO"):
            assert privado not in resp.text

    def test_returns_404_for_missing_servicio(self, client):
        payload = {
            "nombre": "Test",
            "email": "test@test.cl",
            "servicio_id": 9999,
            "fecha": _future_date(),
            "hora": "10:00",
        }
        resp = client.post("/citas", json=payload)
        assert resp.status_code == 404

    def test_hora_must_match_pattern(self, client, db):
        s = _seed_servicio(db)
        payload = {
            "nombre": "Test",
            "email": "test@test.cl",
            "servicio_id": s.id,
            "fecha": _future_date(),
            "hora": "25:99",  # invalid
        }
        resp = client.post("/citas", json=payload)
        assert resp.status_code == 422


class TestObtenerCita:
    def test_returns_404_for_missing(self, client, auth_headers):
        resp = client.get("/citas/9999", headers=auth_headers)
        assert resp.status_code == 404

    def test_returns_cita_by_id(self, client, auth_headers, db):
        s = _seed_servicio(db)
        p = Paciente(nombre="Test")
        db.add(p)
        db.commit()
        db.refresh(p)

        cita = Cita(
            fecha=date.today() + timedelta(days=3),
            hora=time(10, 0),
            duracion=60,
            estado=EstadoCita.PENDIENTE,
            paciente_id=p.id,
            servicio_id=s.id,
        )
        db.add(cita)
        db.commit()
        db.refresh(cita)

        resp = client.get(f"/citas/{cita.id}", headers=auth_headers)
        assert resp.status_code == 200
        assert resp.json()["id"] == cita.id


class TestActualizarEstado:
    def test_can_cancel_cita(self, client, auth_headers, db):
        s = _seed_servicio(db)
        p = Paciente(nombre="Test")
        db.add(p)
        db.commit()
        db.refresh(p)

        cita = Cita(
            fecha=date.today() + timedelta(days=3),
            hora=time(10, 0),
            duracion=60,
            estado=EstadoCita.PENDIENTE,
            paciente_id=p.id,
            servicio_id=s.id,
        )
        db.add(cita)
        db.commit()
        db.refresh(cita)

        with patch("routers.citas.calendar_service"):
            resp = client.patch(
                f"/citas/{cita.id}/estado",
                json={"estado": "cancelada"},
                headers=auth_headers,
            )
        assert resp.status_code == 200
        assert resp.json()["estado"] == "cancelada"

    def test_returns_404_for_missing_cita(self, client, auth_headers):
        resp = client.patch("/citas/9999/estado", json={"estado": "cancelada"}, headers=auth_headers)
        assert resp.status_code == 404

    def test_rejects_unknown_estado(self, client, auth_headers, db):
        cita = _seed_cita(db, _seed_servicio(db))
        resp = client.patch(f"/citas/{cita.id}/estado", json={"estado": "otro"}, headers=auth_headers)
        assert resp.status_code == 422

    def test_completing_keeps_calendar_event(self, client, auth_headers, db):
        cita = _seed_cita(db, _seed_servicio(db))
        cita.google_event_id = "evt-1"
        db.commit()
        with patch("routers.citas.calendar_service") as cal:
            resp = client.patch(f"/citas/{cita.id}/estado", json={"estado": "completada"}, headers=auth_headers)
            cal.delete_event.assert_not_called()
        assert resp.json()["google_event_id"] == "evt-1"

    def test_admin_cancel_wins_over_patient_confirmation(self, client, auth_headers, db):
        cita = _seed_cita(db, _seed_servicio(db), confirm_token="tok-ok")
        client.post("/citas/confirmar/tok-ok", json={"asistira": True})
        client.patch(f"/citas/{cita.id}/estado", json={"estado": "cancelada"}, headers=auth_headers)
        assert client.post("/citas/confirmar/tok-ok", json={"asistira": True}).status_code == 409


def _seed_cita(db, servicio, *, confirm_token=None, fecha_offset=3):
    p = Paciente(nombre="Test Paciente", email="pac@test.cl", telefono="+56912345678")
    db.add(p)
    db.commit()
    db.refresh(p)
    cita = Cita(
        fecha=date.today() + timedelta(days=fecha_offset),
        hora=time(10, 0),
        duracion=60,
        estado=EstadoCita.PENDIENTE,
        paciente_id=p.id,
        servicio_id=servicio.id,
        confirm_token=confirm_token,
    )
    db.add(cita)
    db.commit()
    db.refresh(cita)
    return cita


class TestConfirmacion:
    def test_ver_confirmacion(self, client, db):
        s = _seed_servicio(db)
        cita = _seed_cita(db, s, confirm_token="tok-abc")

        resp = client.get("/citas/confirmar/tok-abc")
        assert resp.status_code == 200
        body = resp.json()
        assert body["servicio"] == s.nombre
        assert body["paciente_confirmo"] is None

    def test_ver_confirmacion_bad_token_404(self, client):
        assert client.get("/citas/confirmar/nope").status_code == 404

    def test_paciente_confirma_asistencia(self, client, db):
        s = _seed_servicio(db)
        cita = _seed_cita(db, s, confirm_token="tok-yes")

        resp = client.post("/citas/confirmar/tok-yes", json={"asistira": True})
        assert resp.status_code == 200
        assert resp.json()["paciente_confirmo"] is True

        db.refresh(cita)
        assert cita.estado == EstadoCita.CONFIRMADA
        assert cita.paciente_confirmo is True

    def test_paciente_cancela_borra_evento_calendar(self, client, db):
        s = _seed_servicio(db)
        cita = _seed_cita(db, s, confirm_token="tok-no")
        cita.google_event_id = "evt-123"
        db.commit()

        with patch("routers.citas.calendar_service") as cal:
            resp = client.post("/citas/confirmar/tok-no", json={"asistira": False})
            assert resp.status_code == 200
            cal.delete_event.assert_called_once_with("evt-123")

        db.refresh(cita)
        assert cita.estado == EstadoCita.CANCELADA
        assert cita.paciente_confirmo is False

    @pytest.mark.parametrize("estado", [EstadoCita.CANCELADA, EstadoCita.COMPLETADA])
    def test_link_no_reactiva_cita_cerrada(self, client, db, estado):
        cita = _seed_cita(db, _seed_servicio(db), confirm_token="tok-old")
        cita.estado = estado
        db.commit()

        assert client.post("/citas/confirmar/tok-old", json={"asistira": True}).status_code == 409

        db.refresh(cita)
        assert cita.estado == estado
        assert cita.paciente_confirmo is None


class TestPrecioFinalConPromo:
    def test_precio_final_applies_active_promo(self, client, db):
        s = _seed_servicio(db)  # precio "30000"
        # 20% promo for this service, active now (booking applies service-specific promos)
        db.add(Promocion(
            servicio_id=s.id,
            porcentaje_descuento=20,
            fecha_inicio=date.today() - timedelta(days=1),
            fecha_fin=date.today() + timedelta(days=10),
            activo=True,
        ))
        db.commit()

        payload = {
            "nombre": "Promo",
            "apellido": "Cliente",
            "email": "promo@test.cl",
            "servicio_id": s.id,
            "fecha": _future_date(),
            "hora": "12:00",
        }
        with patch("routers.citas.send_welcome"), \
             patch("routers.citas._sync_calendar_on_create"):
            resp = client.post("/citas", json=payload)

        assert resp.status_code == 201
        # 30000 - 20% = 24000
        assert resp.json()["precio_final"] == 24000


class TestSyncCalendarOnCreate:
    def test_persists_event_id(self, db):
        from routers.citas import _sync_calendar_on_create
        from tests.conftest import TestingSessionLocal

        s = _seed_servicio(db)
        cita = _seed_cita(db, s)

        # The function opens its own SessionLocal(); point it at the test DB
        # (shared in-memory engine via StaticPool) and mock the Calendar call.
        with patch("database.SessionLocal", TestingSessionLocal), \
             patch("routers.citas.calendar_service") as cal:
            cal.find_event.return_value = None
            cal.create_event.return_value = "evt-persisted"
            _sync_calendar_on_create(
                cita_id=cita.id,
                paciente_nombre="Test",
                notas=None,
            )

        db.expire_all()
        refreshed = db.query(Cita).filter(Cita.id == cita.id).first()
        assert refreshed.google_event_id == "evt-persisted"


class TestRequiereLogin:
    def test_read_and_update_need_admin(self, client, db):
        cita = _seed_cita(db, _seed_servicio(db))
        assert client.get(f"/citas/{cita.id}").status_code == 401
        r = client.patch(f"/citas/{cita.id}/estado", json={"estado": "cancelada"})
        assert r.status_code == 401
        db.refresh(cita)
        assert cita.estado == EstadoCita.PENDIENTE


class TestSyncCita:
    def test_does_not_duplicate_or_sync_cancelled(self, db):
        from routers.citas import sync_cita

        s = _seed_servicio(db)
        synced = _seed_cita(db, s)
        synced.google_event_id = "evt-old"
        synced.paciente.email = "otro@test.cl"  # emails are unique
        db.commit()
        cancelled = _seed_cita(db, s)
        cancelled.estado = EstadoCita.CANCELADA
        db.commit()

        with patch("routers.citas.calendar_service") as cal:
            assert sync_cita(db, synced.id) is True
            assert sync_cita(db, cancelled.id) is True  # nothing to do
            cal.create_event.assert_not_called()

    def test_recreates_event_when_patient_says_no_then_yes(self, client, db):
        from routers.citas import sync_cita

        cita = _seed_cita(db, _seed_servicio(db), confirm_token="tok")
        cita.google_event_id = "evt-old"
        db.commit()

        with patch("routers.citas.calendar_service") as cal:
            cal.delete_event.return_value = True
            cal.find_event.return_value = None
            cal.create_event.return_value = "evt-new"
            client.post("/citas/confirmar/tok", json={"asistira": False})
            client.post("/citas/confirmar/tok", json={"asistira": True})
            assert sync_cita(db, cita.id) is True

        db.refresh(cita)
        assert cita.google_event_id == "evt-new"

    def test_keeps_event_id_when_google_delete_fails(self, client, auth_headers, db):
        cita = _seed_cita(db, _seed_servicio(db))
        cita.google_event_id = "evt-old"
        db.commit()

        with patch("routers.citas.calendar_service") as cal:
            cal.delete_event.return_value = False
            client.patch(f"/citas/{cita.id}/estado", json={"estado": "cancelada"}, headers=auth_headers)

        db.refresh(cita)
        assert cita.google_event_id == "evt-old"

    def test_removes_event_when_saving_its_id_fails(self, db):
        from routers.citas import sync_cita

        cita_id = _seed_cita(db, _seed_servicio(db)).id
        with patch("routers.citas.calendar_service") as cal, \
             patch.object(Session, "commit", side_effect=RuntimeError("db down")):
            cal.find_event.return_value = None
            cal.create_event.return_value = "evt-orphan"
            with pytest.raises(RuntimeError):
                sync_cita(db, cita_id)
        cal.delete_event.assert_called_once_with("evt-orphan")

    def test_failed_calendar_search_is_logged_as_error(self, db, caplog):
        """e.g. an expired Google token: the developer must be emailed, and no event duplicated."""
        from routers.citas import sync_cita

        cita_id = _seed_cita(db, _seed_servicio(db)).id
        with patch("routers.citas.calendar_service") as cal:
            cal.find_event.side_effect = RuntimeError("token expirado")
            assert sync_cita(db, cita_id) is False
        cal.create_event.assert_not_called()
        assert any(r.levelname == "ERROR" and "Calendar search failed" in r.message for r in caplog.records)

    def test_failed_reschedule_is_remembered_and_retried(self, client, auth_headers, db):
        from routers.citas import sync_cita

        cita = _seed_cita(db, _seed_servicio(db))
        cita.google_event_id = "evt"
        db.commit()
        nueva = date.today() + timedelta(days=9)

        with patch("routers.citas.calendar_service") as cal:
            cal.update_event.return_value = False
            r = client.patch(f"/citas/{cita.id}/estado", json={"fecha": nueva.isoformat()}, headers=auth_headers)
            assert r.status_code == 200
            db.refresh(cita)
            assert cita.calendar_pendiente is True

            cal.update_event.return_value = True
            assert sync_cita(db, cita.id) is True
            assert cal.update_event.call_args.kwargs["fecha"] == nueva
        db.refresh(cita)
        assert cita.calendar_pendiente is False

    def test_links_hand_typed_event_instead_of_duplicating(self, db):
        from routers.citas import sync_cita

        s = _seed_servicio(db)
        cita = _seed_cita(db, s)
        with patch("routers.citas.calendar_service") as cal:
            cal.find_event.return_value = "evt-manual"
            assert sync_cita(db, cita.id) is True
            cal.create_event.assert_not_called()
        db.refresh(cita)
        assert cita.google_event_id == "evt-manual"

    def test_does_not_link_event_of_another_cita(self, db):
        from routers.citas import sync_cita

        s = _seed_servicio(db)
        otra = _seed_cita(db, s)
        otra.google_event_id = "evt-otra"
        otra.paciente.email = "otro@test.cl"
        db.commit()
        cita = _seed_cita(db, s)
        with patch("routers.citas.calendar_service") as cal:
            cal.find_event.return_value = "evt-otra"
            cal.create_event.return_value = "evt-propio"
            assert sync_cita(db, cita.id) is True
        db.refresh(cita)
        assert cita.google_event_id == "evt-propio"

    def test_never_deletes_hand_typed_event_when_saving_fails(self, db):
        from routers.citas import sync_cita

        cita_id = _seed_cita(db, _seed_servicio(db)).id
        with patch("routers.citas.calendar_service") as cal, \
             patch.object(Session, "commit", side_effect=RuntimeError("db down")):
            cal.find_event.return_value = "evt-manual"
            with pytest.raises(RuntimeError):
                sync_cita(db, cita_id)
        cal.delete_event.assert_not_called()

    def test_does_not_create_when_search_fails(self, db):
        from routers.citas import sync_cita

        cita = _seed_cita(db, _seed_servicio(db))
        with patch("routers.citas.calendar_service") as cal:
            cal.find_event.side_effect = RuntimeError("google down")
            assert sync_cita(db, cita.id) is False
            cal.create_event.assert_not_called()


class TestSyncCalendarEndpoint:
    def _post(self, client, cita_id, headers, *, configured=True, event_id="evt-new"):
        with patch("routers.citas.calendar_configured", return_value=configured), \
             patch("routers.citas.calendar_service") as cal:
            cal.find_event.return_value = None
            cal.create_event.return_value = event_id
            return client.post(f"/admin/citas/{cita_id}/sync-calendar", headers=headers)

    def test_requires_auth(self, client):
        assert client.post("/admin/citas/1/sync-calendar").status_code == 401

    def test_creates_event(self, client, auth_headers, db):
        cita = _seed_cita(db, _seed_servicio(db))
        r = self._post(client, cita.id, auth_headers)
        assert r.status_code == 200
        assert r.json() == {"sincronizada_calendar": True}
        db.refresh(cita)
        assert cita.google_event_id == "evt-new"

    def test_errors(self, client, auth_headers, db):
        cita = _seed_cita(db, _seed_servicio(db))
        assert self._post(client, 9999, auth_headers).status_code == 404
        assert self._post(client, cita.id, auth_headers, configured=False).status_code == 503
        assert self._post(client, cita.id, auth_headers, event_id=None).status_code == 502
        cita.estado = EstadoCita.CANCELADA
        db.commit()
        assert self._post(client, cita.id, auth_headers).status_code == 409
