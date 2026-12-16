"""METAR parsing and flight categories, shared by this skill's scripts."""

import re

CATEGORIES = ["VFR", "MVFR", "IFR", "LIFR"]

TIME = re.compile(r"^(\d{2})(\d{2})(\d{2})Z$")
WIND = re.compile(r"^(\d{3}|VRB)(\d{2,3})(?:G(\d{2,3}))?KT$")
VIS = re.compile(r"^([MP])?(\d+)?(?:(\d+)/(\d+))?SM$")
CLOUD = re.compile(r"^(FEW|SCT|BKN|OVC|VV)(\d{3})(CB|TCU)?$")
TEMP = re.compile(r"^(M?\d{2})/(M?\d{2})?$")
ALTIM = re.compile(r"^A(\d{4})$")
WEATHER = re.compile(
    r"^(-|\+|VC)?(MI|PR|BC|DR|BL|SH|TS|FZ)?(DZ|RA|SN|SG|IC|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|PY|PO|SQ|FC|SS|DS)+$"
)


def _signed(text: str) -> int:
    return -int(text[1:]) if text.startswith("M") else int(text)


def visibility_sm(token: str, whole: int | None = None) -> float | None:
    """Statute miles from a visibility group: 10SM, P6SM, 1/2SM, M1/4SM."""
    m = VIS.match(token)
    if not m:
        return None
    value = float(m.group(2) or 0)
    if m.group(3):
        value += int(m.group(3)) / int(m.group(4))
    if whole is not None:
        value += whole
    return value


def ceiling_ft(clouds: list[dict]) -> int | None:
    """Height of the lowest broken, overcast or vertical-visibility layer."""
    bases = [
        c["base_ft"]
        for c in clouds
        if c["cover"] in ("BKN", "OVC", "OVX", "VV")
        and c["base_ft"] is not None
    ]
    return min(bases) if bases else None


def category(ceiling: int | None, vis: float | None) -> str | None:
    """Flight category from resources/flight-categories.md, if measured."""
    if ceiling is None and vis is None:
        return None
    worst = 0
    if ceiling is not None:
        if ceiling < 500:
            worst = 3
        elif ceiling < 1000:
            worst = 2
        elif ceiling <= 3000:
            worst = 1
    if vis is not None:
        if vis < 1:
            worst = max(worst, 3)
        elif vis < 3:
            worst = max(worst, 2)
        elif vis <= 5:
            worst = max(worst, 1)
    return CATEGORIES[worst]


def parse_metar(raw: str) -> dict:
    """Decode one METAR or SPECI report. Remarks after RMK stay raw."""
    body, _, remarks = raw.strip().partition(" RMK ")
    tokens = body.split()
    out = {
        "raw": raw.strip(),
        "type": None,
        "station": None,
        "day": None,
        "time_utc": None,
        "auto": False,
        "wind_dir_deg": None,
        "wind_kt": None,
        "gust_kt": None,
        "visibility_sm": None,
        "weather": [],
        "clouds": [],
        "temp_c": None,
        "dewpoint_c": None,
        "altimeter_inhg": None,
        "remarks": remarks or None,
    }
    if tokens and tokens[0] in ("METAR", "SPECI"):
        out["type"] = tokens.pop(0)
    if tokens:
        out["station"] = tokens.pop(0)
    pending_whole = None
    for tok in tokens:
        if tok in ("AUTO", "COR"):
            out["auto"] = out["auto"] or tok == "AUTO"
            continue
        if tok in ("CLR", "SKC", "NCD", "NSC"):
            continue
        m = TIME.match(tok)
        if m and out["time_utc"] is None:
            out["day"] = int(m.group(1))
            out["time_utc"] = f"{m.group(2)}:{m.group(3)}"
            continue
        m = WIND.match(tok)
        if m:
            out["wind_dir_deg"] = (
                None if m.group(1) == "VRB" else int(m.group(1))
            )
            out["wind_kt"] = int(m.group(2))
            out["gust_kt"] = int(m.group(3)) if m.group(3) else None
            continue
        if tok.isdigit() and len(tok) == 1:
            pending_whole = int(tok)
            continue
        vis = visibility_sm(tok, pending_whole)
        if vis is not None:
            out["visibility_sm"] = vis
            pending_whole = None
            continue
        m = CLOUD.match(tok)
        if m:
            out["clouds"].append(
                {
                    "cover": m.group(1),
                    "base_ft": int(m.group(2)) * 100,
                    "type": m.group(3),
                }
            )
            continue
        m = TEMP.match(tok)
        if m:
            out["temp_c"] = _signed(m.group(1))
            out["dewpoint_c"] = _signed(m.group(2)) if m.group(2) else None
            continue
        m = ALTIM.match(tok)
        if m:
            out["altimeter_inhg"] = int(m.group(1)) / 100
            continue
        if WEATHER.match(tok):
            out["weather"].append(tok)
    out["ceiling_ft"] = ceiling_ft(out["clouds"])
    out["flight_category"] = category(out["ceiling_ft"], out["visibility_sm"])
    return out
