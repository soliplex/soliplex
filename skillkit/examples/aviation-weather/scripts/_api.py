"""ICAO station codes and service responses, shared by this skill's scripts."""

from soliplex import http


def check_station(code: str) -> str:
    """Return 'code' as an upper-case four-character ICAO airport code."""
    code = code.strip().upper()
    if len(code) != 4 or not code.isalnum():
        raise ValueError(f"not an ICAO airport code: {code!r}")
    return code


def response_text(resp: http.Response) -> str:
    """Return the body of a 200 response, '' for 204, and raise otherwise."""
    if resp["status"] == 204:
        return ""
    if resp["status"] != 200:
        raise RuntimeError(f"aviationweather.gov returned {resp['status']}")
    return resp["text"]
