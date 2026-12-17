from _api import check_station
from _api import response_text
from _metar import parse_metar

from soliplex import http

API = "https://aviationweather.gov/api/data/metar"


async def main(stations: list[str], hours: int = 1) -> list[dict]:
    """Latest METAR observations for up to 10 ICAO airport codes.

    Decoded from the raw reports.
    """
    if not stations or len(stations) > 10:
        raise ValueError("give 1 to 10 station codes")
    if hours < 1 or hours > 24:
        raise ValueError("hours must be 1 to 24")
    ids = ",".join(check_station(s) for s in stations)
    resp = await http.get(API, {"ids": ids, "format": "raw", "hours": hours})
    return [
        parse_metar(line)
        for line in response_text(resp).splitlines()
        if line.strip()
    ]
