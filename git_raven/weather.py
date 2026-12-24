"""Today's forecast for the raven's sky, from Open-Meteo (free, no key needed)."""
from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
import urllib.parse
import urllib.request

GEO = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"


def _get(url: str, params: dict) -> dict:
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}",
                                 headers={"User-Agent": "git-raven"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def _place(location: str):
    """(lat, lon) for "lat,lon" or a place name; None when nothing matches."""
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", location)
    if m:
        return float(m.group(1)), float(m.group(2))
    first = location.split(",")[0].strip()
    plain = unicodedata.normalize("NFKD", first).encode("ascii", "ignore").decode()
    tries = [location.strip(), first, plain]
    if plain.endswith("e"):
        tries.append(plain[:-1] + "a")          # Prishtine -> Prishtina and the like
    for name in dict.fromkeys(t for t in tries if t):
        res = _get(GEO, {"name": name, "count": 1}).get("results") or []
        if res:
            return res[0]["latitude"], res[0]["longitude"]
    return None


def kind_for(code: int):
    """WMO weather code -> (kind, intensity 0..1)."""
    if code <= 1:
        return "clear", 0.0
    if code == 2:
        return "clouds", 0.4
    if code == 3:
        return "overcast", 0.8
    if code in (45, 48):
        return "fog", 0.7
    if 51 <= code <= 57:
        return "rain", 0.3
    if code in (61, 66, 80):
        return "rain", 0.55
    if code in (63, 81):
        return "rain", 0.75
    if code in (65, 67, 82):
        return "rain", 1.0
    if code in (71, 85):
        return "snow", 0.4
    if code in (73, 77):
        return "snow", 0.7
    if code in (75, 86):
        return "snow", 1.0
    if code >= 95:
        return "storm", 1.0
    return "clouds", 0.4


def fetch_weather(location: str) -> dict | None:
    """Today's weather where `location` is, or None if it can't be found."""
    place = _place(location)
    if not place:
        return None
    lat, lon = place
    d = _get(FORECAST, {
        "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 1,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,wind_speed_10m_max",
    })["daily"]
    kind, intensity = kind_for(int(d["weather_code"][0]))
    return {
        "kind": kind, "intensity": intensity, "code": int(d["weather_code"][0]),
        "wind": float(d["wind_speed_10m_max"][0] or 0.0),
        "tmax": d["temperature_2m_max"][0], "tmin": d["temperature_2m_min"][0],
        "date": dt.date.fromisoformat(d["time"][0]), "south": lat < 0,
    }
