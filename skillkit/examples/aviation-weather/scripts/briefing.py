import asyncio
import json

from _api import check_station
from _api import response_text
from _metar import CATEGORIES
from _metar import category
from _metar import parse_metar

from soliplex import http

API = "https://aviationweather.gov/api/data/"


def visibility(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v).rstrip("+"))


def taf_ceiling(clouds: list[dict]) -> int | None:
    bases = [
        c["base"]
        for c in clouds
        if c.get("cover") in ("BKN", "OVC", "OVX", "VV")
        and c.get("base") is not None
    ]
    return min(bases) if bases else None


def rows(resp: http.Response) -> list:
    return json.loads(response_text(resp) or "[]")


async def main(station: str) -> dict:
    """Current METAR, TAF and airport facts for one ICAO airport code.

    Includes the worst flight category in the forecast.
    """
    sid = check_station(station)
    metar_resp, taf_resp, airport_resp = await asyncio.gather(
        http.get(API + "metar", {"ids": sid, "format": "raw"}),
        http.get(API + "taf", {"ids": sid, "format": "json"}),
        http.get(API + "airport", {"ids": sid, "format": "json"}),
    )
    lines = [ln for ln in response_text(metar_resp).splitlines() if ln.strip()]
    metar = parse_metar(lines[0]) if lines else None
    tafs = rows(taf_resp)
    airports = rows(airport_resp)
    periods = []
    if tafs:
        for f in tafs[0].get("fcsts") or []:
            periods.append(
                {
                    "change": f.get("fcstChange") or "BASE",
                    "from_epoch": f.get("timeFrom"),
                    "category": category(
                        taf_ceiling(f.get("clouds") or []),
                        visibility(f.get("visib")),
                    ),
                }
            )
    measured = [p["category"] for p in periods if p["category"] is not None]
    # Monty calls a list method but cannot take one as a value.
    worst = (
        max(measured, key=lambda c: CATEGORIES.index(c)) if measured else None
    )
    airport = airports[0] if airports else {}
    return {
        "station": sid,
        "name": (airport.get("name") or "").strip(),
        "elevation_ft": airport.get("elev"),
        "now": metar,
        "forecast": {
            "raw": tafs[0].get("rawTAF") if tafs else None,
            "worst_category": worst,
            "periods": periods,
        },
        "runways": [r["id"] for r in airport.get("runways") or []],
    }
