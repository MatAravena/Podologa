"""Google rejects events whose dateTime has neither an offset nor a timeZone."""
from datetime import date, time
from unittest.mock import MagicMock, patch

from integrations import google_calendar as gc


def test_events_are_sent_with_timezone():
    api = MagicMock()
    events = api.events.return_value
    events.insert.return_value.execute.return_value = {"id": "evt"}
    events.get.return_value.execute.return_value = {"id": "evt"}

    with patch.object(gc, "_is_configured", return_value=True), \
         patch.object(gc, "_build_service", return_value=api):
        svc = gc.GoogleCalendarService()
        assert svc.create_event(date(2027, 1, 5), time(10, 0), 60, "Ana", "Podología") == "evt"
        assert svc.update_event("evt", date(2027, 1, 6), time(11, 0), 60) is True

    for call in (events.insert, events.update):
        body = call.call_args.kwargs["body"]
        assert body["start"]["timeZone"] == "America/Santiago"
        assert body["end"]["timeZone"] == "America/Santiago"


def _service(api):
    return patch.object(gc, "_is_configured", return_value=True), patch.object(gc, "_build_service", return_value=api)


def test_find_event_matches_same_time_and_name():
    api = MagicMock()

    def event(id_, summary, start):
        return {"id": id_, "summary": summary, "start": start}

    api.events.return_value.list.return_value.execute.return_value = {"items": [
        event("dia-completo", "María vacaciones", {"date": "2027-01-05"}),
        event("otra-hora", "María Pérez", {"dateTime": "2027-01-05T11:00:00-03:00"}),
        event("otra-persona", "Juan Soto", {"dateTime": "2027-01-05T10:00:00-03:00"}),
        event("manual", "maria uñas", {"dateTime": "2027-01-05T10:00:00-03:00"}),
    ]}
    a, b = _service(api)
    with a, b:
        svc = gc.GoogleCalendarService()
        assert svc.find_event(date(2027, 1, 5), time(10, 0), "María Pérez") == "manual"
        assert svc.find_event(date(2027, 1, 5), time(10, 0), "Rosa Díaz") is None


def test_delete_counts_already_deleted_as_success():
    for status, expected in ((410, True), (500, False)):
        exc = Exception("google")
        exc.resp = MagicMock(status=status)
        api = MagicMock()
        api.events.return_value.delete.return_value.execute.side_effect = exc
        a, b = _service(api)
        with a, b:
            assert gc.GoogleCalendarService().delete_event("evt") is expected
