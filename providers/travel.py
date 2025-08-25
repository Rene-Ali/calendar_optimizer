import os, requests
from datetime import datetime
from dateutil import tz

TZ = tz.gettz("Europe/Vienna")

class TravelMode:
    DRIVING = "driving"
    WALKING = "walking"
    BICYCLING = "bicycling"
    TRANSIT = "transit"

def google_distance_minutes(origin: str, destination: str, when: datetime, mode: str = TravelMode.DRIVING) -> int:
    """
    origin/destination: Adresse oder 'lat,lon'
    when: Abfahrtszeit (Zukunft!) -> duration_in_traffic nur für driving
    """
    api_key = os.environ.get("GOOGLE_MAPS_API_KEY")
    if not api_key:
        raise RuntimeError("GOOGLE_MAPS_API_KEY fehlt")

    url = "https://maps.googleapis.com/maps/api/distancematrix/json"
    params = {
        "origins": origin,
        "destinations": destination,
        "mode": mode,
        "key": api_key,
    }
    # Traffic nur bei driving & future departure_time
    if mode == TravelMode.DRIVING and when:
        params["departure_time"] = int(when.timestamp())

    r = requests.get(url, params=params, timeout=15)
    r.raise_for_status()
    data = r.json()
    rows = data.get("rows", [])
    if not rows or not rows[0]["elements"]:
        return 0
    el = rows[0]["elements"][0]
    if el.get("status") != "OK":
        return 0
    # Mit Verkehr, wenn vorhanden
    sec = el.get("duration_in_traffic", el.get("duration", {})).get("value", 0)
    return int(round(sec / 60))
