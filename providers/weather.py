# providers/weather.py
from __future__ import annotations
from typing import Dict, Any
import math
import datetime as _dt

def open_meteo_hourly(lat: float, lon: float) -> Dict[str, Any]:
    """
    Offline-Stub für stündliche Wetterdaten (24h).
    - Deterministisch aus lat/lon + Tagesnummer
    - Liefert Keys wie echte API: "hourly": {"temperature_2m": [...], "precipitation": [...], "wind_speed_10m": [...]}
    """
    now = _dt.datetime.utcnow()
    day_seed = (int(abs(lat) * 10) + int(abs(lon) * 10) + now.timetuple().tm_yday) % 7

    temps = []
    precs = []
    winds = []

    # Grundtemp 18–24°C je nach seed; leichte Tagesschwankung (Sinus)
    base = 18 + day_seed
    for h in range(24):
        diurnal = 3.5 * math.sin((h - 14) / 24 * 2 * math.pi)  # warm am Nachmittag
        temp = base + diurnal
        temps.append(round(temp, 1))

        # leichte, seltene Niederschläge
        precip = 0.0
        if day_seed in (1, 4) and 16 <= h <= 19:
            precip = 0.6  # mm/h
        precs.append(round(precip, 2))

        # Wind 1–6 m/s
        wind = 2.0 + (day_seed % 3) + 1.5 * math.sin((h + day_seed) / 24 * 2 * math.pi)
        winds.append(round(max(wind, 0.5), 1))

    return {
        "hourly": {
            "temperature_2m": temps,
            "precipitation": precs,
            "wind_speed_10m": winds,
        }
    }

def clothing_advice(temp_c: float, precip_mm: float, wind_ms: float) -> str:
    """
    Einfache Outfit-Empfehlung basierend auf Temperatur, Niederschlag, Wind.
    """
    tips = []

    if temp_c >= 26:
        tips.append("Leichtes T-Shirt / Shorts")
    elif temp_c >= 18:
        tips.append("T-Shirt, evtl. leichte Jacke")
    elif temp_c >= 10:
        tips.append("Langarm + leichte Jacke")
    else:
        tips.append("Warme Jacke / Layering")

    if precip_mm >= 0.5:
        tips.append("Regenjacke / Schirm")
    elif 0 < precip_mm < 0.5:
        tips.append("Wasserabweisend sinnvoll")

    if wind_ms >= 5:
        tips.append("Winddichte Schicht")

    return " | ".join(tips) or "Kein spezieller Hinweis"
