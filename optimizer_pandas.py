import os
import pandas as pd
from providers.travel import google_distance_minutes, TravelMode
from providers.weather import open_meteo_hourly, clothing_advice
from providers.geocode import normalize_location

def build_df(events: list[dict]) -> pd.DataFrame:
    """
    Baut ein DataFrame mit Spalten: start (pd.Timestamp), end (pd.Timestamp), raw (Original-Event-Dict).
    Erwartet in jedem Event mindestens keys 'start' und 'end' (ISO-String oder datetime).
    """
    rows = []
    for ev in events:
        start = pd.to_datetime(ev["start"])
        end = pd.to_datetime(ev["end"])
        rows.append({"start": start, "end": end, "raw": ev})
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values("start").reset_index(drop=True)
    return df

def add_travel_blocks_for_day(
    day_df: pd.DataFrame,
    travel_mode: str,
    leave_buffer_min: int = 5,
    demo_minutes: int = 15
) -> list[dict]:
    """
    Erzeuge Travel-Blöcke zwischen aufeinanderfolgenden externen Terminen (mit Location).
    - Nutzt Google Distance Matrix, wenn GOOGLE_MAPS_API_KEY gesetzt ist.
    - Fällt sonst automatisch auf demo_minutes zurück.
    """
    travel_blocks = []
    if day_df is None or day_df.empty:
        return travel_blocks

    # nach Start sortieren
    day_df = day_df.sort_values("start")
    rows = list(day_df.itertuples(index=False))

    has_api_key = bool(os.environ.get("GOOGLE_MAPS_API_KEY"))

    for i in range(len(rows) - 1):
        cur = rows[i].raw
        nxt = rows[i + 1].raw

        # Location normalisieren
        loc_a = normalize_location((cur or {}).get("location", ""))
        loc_b = normalize_location((nxt or {}).get("location", ""))

        if not loc_a or not loc_b:
            continue

        depart = rows[i].end  # Abfahrt nach erstem Termin

        minutes = None
        if has_api_key:
            try:
                minutes = google_distance_minutes(loc_a, loc_b, when=depart, mode=travel_mode)
            except RuntimeError:
                # z. B. wenn Key fehlt oder API down -> Demo-Fallback
                minutes = demo_minutes
        else:
            minutes = demo_minutes

        if not isinstance(minutes, (int, float)) or minutes <= 0:
            continue

        start_block = depart - pd.Timedelta(minutes=leave_buffer_min)
        end_block = depart + pd.Timedelta(minutes=int(minutes))

        travel_blocks.append({
            "id": None,
            "summary": f"[TRAVEL] {loc_a} → {loc_b}",
            "start": start_block.to_pydatetime(),
            "end": end_block.to_pydatetime(),
            "duration_min": int(minutes) + int(leave_buffer_min),
            "attendees": 0,
            "locked": True,
            "score": 9999,
            "day": rows[i].start.date()
        })

    return travel_blocks

def day_weather_tip(lat: float, lon: float) -> str:
    js = open_meteo_hourly(lat, lon)
    hourly = js.get("hourly", {})
    temps = hourly.get("temperature_2m", [])
    precs = hourly.get("precipitation", [])
    winds = hourly.get("wind_speed_10m", [])
    if not temps or not precs or not winds:
        return ""
    temp_c = float(temps[0]); precip_mm = float(precs[0]); wind_ms = float(winds[0])
    return clothing_advice(temp_c, precip_mm, wind_ms)

def optimize_with_focus(
    events: list[dict],
    travel_mode: str = "driving",
    leave_buffer_min: int = 5
) -> list[dict]:
    """
    Simple Pipeline:
    - Events -> DataFrame
    - Pro Tag Travel-Blöcke berechnen
    - Original-Events + Travel-Blöcke zu einer sortierten Liste zusammenführen
    Rückgabe: Liste von Blöcken (Events + Travel) mit einheitlichen Keys.
    """
    df = build_df(events)
    if df.empty:
        return []

    result: list[dict] = []

    for day, day_df in df.groupby(df["start"].dt.date, sort=True):
        # Original-Events normalisieren
        for row in day_df.itertuples(index=False):
            ev = row.raw if isinstance(row.raw, dict) else {}
            attendees_val = ev.get("attendees", 0)
            attendees = len(attendees_val) if isinstance(attendees_val, list) else int(attendees_val or 0)

            result.append({
                "id": ev.get("id"),
                "summary": ev.get("summary", ""),
                "start": row.start.to_pydatetime(),
                "end": row.end.to_pydatetime(),
                "duration_min": int((row.end - row.start).total_seconds() // 60),
                "attendees": attendees,
                "locked": bool(ev.get("locked", False)),
                "score": int(ev.get("score", 0)),
                "day": day
            })

        # Travel-Blöcke hinzufügen
        result.extend(add_travel_blocks_for_day(day_df, travel_mode=travel_mode, leave_buffer_min=leave_buffer_min))

    # global sortieren
    result.sort(key=lambda x: x["start"])
    return result
