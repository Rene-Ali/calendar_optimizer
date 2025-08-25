from providers.travel import google_distance_minutes, TravelMode
from providers.weather import open_meteo_hourly, clothing_advice
from providers.geocode import normalize_location

def add_travel_blocks_for_day(day_df: pd.DataFrame, travel_mode: str, leave_buffer_min: int = 5) -> list[dict]:
    """
    Erzeuge Travel-Blöcke zwischen aufeinanderfolgenden externen Terminen (mit Location).
    Erwartet: Spalte raw['location'] im Event (Google-Calendar-Item).
    """
    travel_blocks = []
    # nach Start sortieren
    day_df = day_df.sort_values("start")
    rows = list(day_df.itertuples(index=False))
    for i in range(len(rows)-1):
        cur = rows[i].raw
        nxt = rows[i+1].raw
        loc_a = normalize_location(cur.get("location", ""))
        loc_b = normalize_location(nxt.get("location", ""))

        if not loc_a or not loc_b:
            continue

        depart = rows[i].end  # Abfahrt nach erstem Termin
        minutes = google_distance_minutes(loc_a, loc_b, when=depart, mode=travel_mode)
        if minutes <= 0:
            continue
        start_block = depart - pd.Timedelta(minutes=leave_buffer_min)
        end_block = depart + pd.Timedelta(minutes=minutes)
        travel_blocks.append({
            "id": None,
            "summary": f"[TRAVEL] {loc_a} → {loc_b}",
            "start": start_block.to_pydatetime(),
            "end": end_block.to_pydatetime(),
            "duration_min": minutes + leave_buffer_min,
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
    # Nimm das nächste verfügbare Zeitfenster
    temp_c = float(temps[0]); precip_mm = float(precs[0]); wind_ms = float(winds[0])
    return clothing_advice(temp_c, precip_mm, wind_ms)
