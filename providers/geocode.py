# Optional: nutze Google Geocoding oder Mapbox, sonst gib einfach String-Adresse an travel.google_distance_minutes()
def normalize_location(loc: str) -> str:
    return (loc or "").strip()
