# providers/geocode.py
from __future__ import annotations
import re
from typing import Optional, Tuple

# Kleine eingebaute Gazetteer (Beispiele für Wien, für Demos erweiterbar)
_GAZETTEER = {
    "stephansplatz 1, wien": (48.20849, 16.37208),
    "mariahilfer straße 10, wien": (48.20046, 16.35310),
    "praterstraße 15, wien": (48.21811, 16.38905),
    "seestadt aspern, wien": (48.22631, 16.50813),
    "wien": (48.20849, 16.37208),
    "vienna": (48.20849, 16.37208),
}

_LATLON_RE = re.compile(
    r"^\s*(?P<lat>[+-]?\d+(?:\.\d+)?)\s*,\s*(?P<lon>[+-]?\d+(?:\.\d+)?)\s*$"
)

def normalize_location(s: str) -> Optional[str]:
    """
    Normiert eine Location-String grob (Trimmen, Whitespace komprimieren, lower-case).
    Gibt None zurück, wenn nach dem Säubern nichts übrig bleibt.
    """
    if not s:
        return None
    s = " ".join(str(s).strip().split())
    return s.lower() or None

def _parse_latlon(text: str) -> Optional[Tuple[float, float]]:
    """Erkennt 'lat,lon' Eingaben."""
    m = _LATLON_RE.match(text)
    if not m:
        return None
    return float(m.group("lat")), float(m.group("lon"))

def latlon_for_location(loc: str) -> Optional[Tuple[float, float]]:
    """
    Offline-Geokodierung:
    - 'lat,lon' direkt unterstützen
    - Gazetteer-Lookup (ein paar Wien-Adressen)
    - ansonsten None
    """
    if not loc:
        return None
    # 1) "lat,lon"?
    ll = _parse_latlon(loc)
    if ll:
        return ll
    # 2) Gazetteer
    key = normalize_location(loc)
    if key and key in _GAZETTEER:
        return _GAZETTEER[key]
    # 3) Keine Treffer
    return None
