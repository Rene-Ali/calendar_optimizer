# providers/travel.py
from __future__ import annotations
from enum import Enum
from math import radians, sin, cos, sqrt, atan2, ceil
from datetime import datetime
from typing import Optional
from .geocode import normalize_location, latlon_for_location

class TravelMode(str, Enum):
    driving = "driving"
    walking = "walking"
    bicycling = "bicycling"
    transit = "transit"

# Durchschnitts-Geschwindigkeiten (urban, konservativ)
_SPEED_KMH = {
    TravelMode.driving: 30.0,
    TravelMode.walking: 5.0,
    TravelMode.bicycling: 15.0,
    TravelMode.transit: 22.0,
}

def _haversine_km(a_lat: float, a_lon: float, b_lat: float, b_lon: float) -> float:
    R = 6371.0088  # km
    dlat = radians(b_lat - a_lat)
    dlon = radians(b_lon - a_lon)
    s = sin(dlat/2)**2 + cos(radians(a_lat)) * cos(radians(b_lat)) * sin(dlon/2)**2
    c = 2 * atan2(sqrt(s), sqrt(1 - s))
    return R * c

def _congestion_factor(ts: Optional[datetime]) -> float:
    """
    Grobe Verkehrs-/Auslastungsfaktoren:
    - Fahrzeiten ~ Rushhour +20% (08–10, 16–18)
    - Mittag +10% (12–13)
    - sonst neutral
    """
    if ts is None:
        return 1.0
    h = ts.hour
    if 8 <= h < 10 or 16 <= h < 18:
        return 1.20
    if 12 <= h < 13:
        return 1.10
    return 1.0

def google_distance_minutes(a: str, b: str, when: Optional[datetime] = None, mode: str = "driving") -> int:
    """
    Offline-Ersatz für Google Distance Matrix:
    - Geokodiert beide Locations (latlon_for_location)
    - Haversine-Distanz -> Zeit via Durchschnitts-Geschwindigkeit je Modus
    - Einfache Rushhour-Anpassung
    - Mindestdauer 5 Minuten, falls sehr nah
    """
    mode_enum = TravelMode(mode) if not isinstance(mode, TravelMode) else mode

    a_norm = normalize_location(a) or ""
    b_norm = normalize_location(b) or ""
    if not a_norm or not b_norm:
        return 0
    if a_norm == b_norm:
        return 5  # minimaler Move

    a_ll = latlon_for_location(a_norm)
    b_ll = latlon_for_location(b_norm)

    if not a_ll or not b_ll:
        # Keine Koordinaten gefunden: pauschaler Fallback (kurze intra-city Strecke)
        base_minutes = 15 if mode_enum in (TravelMode.driving, TravelMode.transit) else 10
        return base_minutes

    dist_km = _haversine_km(a_ll[0], a_ll[1], b_ll[0], b_ll[1])
    speed = _SPEED_KMH.get(mode_enum, 30.0)
    hours = dist_km / max(speed, 1e-6)
    minutes = hours * 60.0

    # Stau-/Auslastungsfaktor
    minutes *= _congestion_factor(when)

    # Sicherheitsuntergrenze
    minutes = max(minutes, 5.0)

    return int(ceil(minutes))
