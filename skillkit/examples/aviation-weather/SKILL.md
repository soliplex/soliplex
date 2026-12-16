---
name: aviation-weather
description: >-
  Current observations (METAR), forecasts (TAF) and airport facts from the
  NOAA Aviation Weather Center (aviationweather.gov) for ICAO airport codes.
version: 1.2.0
network:
  - https://aviationweather.gov/api/data/
---

# Aviation weather

Use these tools when the user asks about current or forecast weather at an
airport, flight conditions (VFR, MVFR, IFR, LIFR), runways or frequencies.

Airports are four-letter ICAO codes. US airports add a `K` to the three-letter
FAA code: `ORD` is `KORD`, `SFO` is `KSFO`. Ask the user when a code is unclear.

## Tools

- `aviation_weather_metar(stations, hours)`: latest observations, decoded.
- `aviation_weather_taf(station)`: the current terminal forecast, one row per
  forecast period.
- `aviation_weather_airport(station)`: name, elevation, runways, frequencies.
- `aviation_weather_briefing(station)`: the three above in one call, plus the
  worst flight category in the forecast.

## Answering

- Quote the raw METAR or TAF text next to the decoded values.
- Times from the service are UTC. Say so.
- Flight category rules are in `resources/flight-categories.md`.
- This data is for situational awareness. It is not an official briefing.
  Pilots get official briefings from 1800wxbrief.com or their national
  provider.
