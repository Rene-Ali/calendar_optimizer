from __future__ import annotations
from typing import List, Dict, Any, Iterable
from datetime import datetime
from dateutil import tz

TZ = tz.gettz("Europe/Vienna")

def _to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.isoformat()

def list_events(service, time_min: datetime, time_max: datetime, calendar_id: str = "primary") -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    page_token = None
    while True:
        resp = service.events().list(
            calendarId=calendar_id,
            timeMin=_to_iso(time_min),
            timeMax=_to_iso(time_max),
            singleEvents=True, orderBy="startTime",
            pageToken=page_token
        ).execute()
        items.extend(resp.get("items", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items

def patch_event_time(service, event_id: str, start_dt: datetime, end_dt: datetime, calendar_id: str = "primary"):
    body = {"start": {"dateTime": _to_iso(start_dt)}, "end": {"dateTime": _to_iso(end_dt)}}
    return service.events().patch(calendarId=calendar_id, eventId=event_id, body=body).execute()

def insert_event(service, summary: str, start_dt: datetime, end_dt: datetime, calendar_id: str = "primary", color_id: str | None = None):
    body = {"summary": summary, "start": {"dateTime": _to_iso(start_dt)}, "end": {"dateTime": _to_iso(end_dt)}}
    if color_id:
        body["colorId"] = color_id
    return service.events().insert(calendarId=calendar_id, body=body).execute()

def delete_events(service, event_ids: Iterable[str], calendar_id: str = "primary"):
    for eid in event_ids:
        service.events().delete(calendarId=calendar_id, eventId=eid).execute()
