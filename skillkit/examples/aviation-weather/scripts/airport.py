import json

from _api import check_station
from _api import response_text

from soliplex import http

API = "https://aviationweather.gov/api/data/airport"


def parse_freqs(text: str) -> list[dict]:
    out = []
    for item in (text or "").split(";"):
        if "," in item:
            use, mhz = item.split(",", 1)
            entry = {"use": use, "mhz": mhz}
            if entry not in out:
                out.append(entry)
    return out


async def main(station: str) -> dict:
    """Name, location, elevation, runways and frequencies of an airport.

    Takes one ICAO airport code.
    """
    resp = await http.get(
        API, {"ids": check_station(station), "format": "json"}
    )
    rows = json.loads(response_text(resp) or "[]")
    if not rows:
        return {"station": station.upper(), "found": False}
    a = rows[0]
    return {
        "station": a["icaoId"],
        "found": True,
        "iata": a.get("iataId"),
        "name": (a.get("name") or "").strip(),
        "state": a.get("state"),
        "country": a.get("country"),
        "lat": a.get("lat"),
        "lon": a.get("lon"),
        "elevation_ft": a.get("elev"),
        "tower": a.get("tower") == "T",
        "runways": [
            {
                "id": r["id"],
                "dimension_ft": r.get("dimension"),
                "surface": r.get("surface"),
            }
            for r in a.get("runways") or []
        ],
        "frequencies": parse_freqs(a.get("freqs")),
    }
