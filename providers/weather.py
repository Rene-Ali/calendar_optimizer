import requests
from datetime import datetime
from dateutil import tz

TZ = tz.gettz("Europe/Vienna")

def open_meteo_hourly(lat: float, lon: float):
    """Holt Temperatur, Niederschlag, Wind (nächstes Zeitfenster)."""
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat, "longitude": lon,
        "hourly": "temperature_2m,precipitation,wind_speed_10m",
        "forecast_days": 1, "timezone": "Europe/Vienna",
    }
    r = requests.get(url, params=params, timeout=15)
    r.raise_for_status()
    return r.json()

def clothing_advice(temp_c: float, precip_mm: float, wind_ms: float) -> str:
    """Sehr einfache Regeln – anpassbar."""
    tips = []
    if temp_c < 5:
        tips.append("Sehr warm anziehen (Jacke/Mütze)")
    elif temp_c < 12:
        tips.append("Warme Jacke")
    elif temp_c > 25:
        tips.append("Leicht kleiden, Wasser mitnehmen")

    if precip_mm >= 0.3:
        tips.append("Regenjacke / Schirm einpacken")
    if wind_ms >= 10:
        tips.append("Windbreaker")

    return " · ".join(tips) if tips else "Normal kleiden"
