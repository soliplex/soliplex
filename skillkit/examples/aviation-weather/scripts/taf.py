import json

from _api import check_station
from _api import response_text

from soliplex import http

API = "https://aviationweather.gov/api/data/taf"


async def main(station: str) -> dict:
    """The current TAF for one ICAO airport code.

    One row per forecast period.
    """
    resp = await http.get(
        API, {"ids": check_station(station), "format": "json"}
    )
    rows = json.loads(response_text(resp) or "[]")
    if not rows:
        return {"station": station.upper(), "found": False}
    t = rows[0]
    return {
        "station": t["icaoId"],
        "found": True,
        "issued_utc": t.get("issueTime"),
        "raw": t.get("rawTAF"),
        "periods": [
            {
                "change": f.get("fcstChange") or "BASE",
                "from_epoch": f.get("timeFrom"),
                "to_epoch": f.get("timeTo"),
                "probability": f.get("probability"),
                "wind_dir_deg": f.get("wdir"),
                "wind_kt": f.get("wspd"),
                "gust_kt": f.get("wgst"),
                "visibility_sm": f.get("visib"),
                "weather": f.get("wxString"),
                "clouds": f.get("clouds") or [],
            }
            for f in t.get("fcsts") or []
        ],
    }
