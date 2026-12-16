#!/usr/bin/env python3
"""
Free, keyless weather & air-quality provider for photo_weather_app v2.

Replaces the blocked IQAir / AirVisual web endpoints with:
1. Primary: Open-Meteo Forecast API + Open-Meteo Air Quality API (free, no API key)
2. Fallback: MET Norway Locationforecast 2.0 API (free, no API key)
3. Resilience: Local JSON cache for temporary network/Wi-Fi drops
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SYNTHETIC_STATION_ID = "00000000000000000001a2b3"
HPA_TO_MMHG = 0.7500616827
CACHE_MAX_AGE_SECONDS = 6 * 3600
USER_AGENT = "photo-weather-frame-v2/2.0 (+https://open-meteo.com)"

WMO_CONDITIONS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Freezing drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Freezing rain",
    71: "Light snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light rain showers",
    81: "Rain showers",
    82: "Heavy rain showers",
    85: "Light snow showers",
    86: "Snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Heavy thunderstorm",
}

METNO_SYMBOLS = {
    "clearsky": "Clear sky",
    "fair": "Mainly clear",
    "partlycloudy": "Partly cloudy",
    "cloudy": "Overcast",
    "fog": "Fog",
    "lightrain": "Light rain",
    "rain": "Moderate rain",
    "heavyrain": "Heavy rain",
    "lightsnow": "Light snow",
    "snow": "Moderate snow",
    "heavysnow": "Heavy snow",
    "rainshowers": "Rain showers",
    "snowshowers": "Snow showers",
    "sleet": "Sleet",
    "thunder": "Thunderstorm",
}


def log(msg: str) -> None:
    sys.stderr.write(f"[weather_provider v2] {msg}\n")
    sys.stderr.flush()


def parse_target_coords() -> tuple[float, float]:
    raw_target = os.environ.get("APP_WEATHER_TARGET_PLACE", "").strip()
    if raw_target:
        parts = [p.strip() for p in raw_target.split(",")]
        if len(parts) == 2:
            try:
                return float(parts[0]), float(parts[1])
            except ValueError:
                pass

    raw_bbox = os.environ.get("APP_WEATHER_MAP_BOX", "").strip()
    if raw_bbox:
        parts = [p.strip() for p in raw_bbox.split(",")]
        if len(parts) == 4:
            try:
                lon1, lat1, lon2, lat2 = map(float, parts)
                return (lat1 + lat2) / 2.0, (lon1 + lon2) / 2.0
            except ValueError:
                pass

    # Default coordinates from .env (Almaty)
    return 43.225805078619366, 76.93205146409034


def http_get_json(url: str, timeout: float = 10.0) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body)


def pm25_to_us_aqi(pm25: float) -> int:
    """Compute US EPA AQI from PM2.5 (µg/m³) when direct us_aqi is unavailable."""
    c = max(0.0, round(pm25, 1))
    breakpoints = [
        (0.0, 9.0, 0, 50),
        (9.1, 35.4, 51, 100),
        (35.5, 55.4, 101, 150),
        (55.5, 125.4, 151, 200),
        (125.5, 225.4, 201, 300),
        (225.5, 500.4, 301, 500),
    ]
    for c_low, c_high, i_low, i_high in breakpoints:
        if c <= c_high:
            c_clamped = max(c, c_low)
            aqi = ((i_high - i_low) / (c_high - c_low)) * (c_clamped - c_low) + i_low
            return int(round(aqi))
    return 500


def convert_pressure(surface_hpa: float | None, msl_hpa: float | None) -> float:
    mode = os.environ.get("APP_WEATHER_PRESSURE_MODE", "surface_mmhg").strip().lower()
    if mode == "msl_hpa" and msl_hpa is not None:
        return round(float(msl_hpa), 0)
    if mode == "msl_mmhg" and msl_hpa is not None:
        return round(float(msl_hpa) * HPA_TO_MMHG, 0)
    hpa = surface_hpa if surface_hpa is not None else (msl_hpa if msl_hpa is not None else 1013.25)
    return round(float(hpa) * HPA_TO_MMHG, 0)


def fetch_open_meteo_weather(lat: float, lon: float) -> dict:
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.6f}",
            "longitude": f"{lon:.6f}",
            "current": ",".join(
                [
                    "temperature_2m",
                    "relative_humidity_2m",
                    "surface_pressure",
                    "pressure_msl",
                    "weather_code",
                    "wind_speed_10m",
                    "wind_direction_10m",
                ]
            ),
            "wind_speed_unit": "ms",
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{params}"
    data = http_get_json(url, timeout=10.0)
    cur = data["current"]

    code = int(cur.get("weather_code", 0))
    condition = WMO_CONDITIONS.get(code, "Cloudy")
    temp = round(float(cur["temperature_2m"]), 1)
    humidity = max(0, min(100, int(round(float(cur.get("relative_humidity_2m", 0))))))
    pressure = convert_pressure(cur.get("surface_pressure"), cur.get("pressure_msl"))
    wind_speed = round(float(cur.get("wind_speed_10m", 0.0)), 1)
    wind_dir = int(round(float(cur.get("wind_direction_10m", 0.0)))) % 360

    return {
        "source": "open-meteo",
        "condition": condition,
        "temperature": temp,
        "humidity": humidity,
        "pressure": pressure,
        "wind_speed": wind_speed,
        "wind_dir": wind_dir,
    }


def fetch_metno_weather(lat: float, lon: float) -> dict:
    url = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat:.4f}&lon={lon:.4f}"
    data = http_get_json(url, timeout=10.0)
    ts0 = data["properties"]["timeseries"][0]["data"]
    details = ts0["instant"]["details"]

    sym = (
        ts0.get("next_1_hours", {}).get("summary", {}).get("symbol_code")
        or ts0.get("next_6_hours", {}).get("summary", {}).get("symbol_code")
        or "cloudy"
    )
    base_sym = sym.split("_")[0]
    condition = "Cloudy"
    for key, label in METNO_SYMBOLS.items():
        if key in base_sym:
            condition = label
            break

    temp = round(float(details["air_temperature"]), 1)
    humidity = max(0, min(100, int(round(float(details.get("relative_humidity", 0))))))
    msl_hpa = details.get("air_pressure_at_sea_level")
    # Approximate local station pressure if only sea-level pressure is returned
    pressure = round(float(msl_hpa) * HPA_TO_MMHG, 0) if msl_hpa is not None else 760.0
    wind_speed = round(float(details.get("wind_speed", 0.0)), 1)
    wind_dir = int(round(float(details.get("wind_from_direction", 0.0)))) % 360

    return {
        "source": "met.no",
        "condition": condition,
        "temperature": temp,
        "humidity": humidity,
        "pressure": pressure,
        "wind_speed": wind_speed,
        "wind_dir": wind_dir,
    }


def fetch_open_meteo_aqi(lat: float, lon: float) -> tuple[int, float]:
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.6f}",
            "longitude": f"{lon:.6f}",
            "current": "us_aqi,pm2_5,pm10",
        }
    )
    url = f"https://air-quality-api.open-meteo.com/v1/air-quality?{params}"
    data = http_get_json(url, timeout=10.0)
    cur = data.get("current", {})

    pm25_raw = cur.get("pm2_5")
    pm25 = round(float(pm25_raw), 1) if pm25_raw is not None else 0.0

    aqi_raw = cur.get("us_aqi")
    if aqi_raw is not None:
        aqi = max(0, int(round(float(aqi_raw))))
    else:
        aqi = pm25_to_us_aqi(pm25)

    return aqi, pm25


def cache_path() -> Path:
    app_root = Path(__file__).resolve().parent.parent
    cache_dir = app_root / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / "last_station_response.json"


def load_cache(max_age: int = CACHE_MAX_AGE_SECONDS) -> dict | None:
    cp = cache_path()
    if not cp.exists():
        return None
    try:
        payload = json.loads(cp.read_text(encoding="utf-8"))
        ts = float(payload.get("saved_at", 0))
        if time.time() - ts <= max_age:
            return payload.get("response")
    except Exception:
        return None
    return None


def save_cache(response_obj: dict) -> None:
    try:
        cp = cache_path()
        tmp = cp.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"saved_at": time.time(), "response": response_obj}, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(cp)
    except Exception as exc:
        log(f"Warning: could not update weather cache: {exc}")


def build_station_response() -> dict:
    lat, lon = parse_target_coords()
    cached = load_cache()

    weather = None
    try:
        weather = fetch_open_meteo_weather(lat, lon)
    except Exception as exc:
        log(f"Open-Meteo weather failed ({exc}), trying MET Norway fallback...")
        try:
            weather = fetch_metno_weather(lat, lon)
        except Exception as exc2:
            log(f"MET Norway fallback failed ({exc2})")

    if weather is None:
        if cached is not None:
            log("Serving cached weather response due to temporary network failure.")
            return cached
        raise RuntimeError("All free weather providers unreachable and no valid cache available")

    aqi = 0
    pm25 = 0.0
    try:
        aqi, pm25 = fetch_open_meteo_aqi(lat, lon)
    except Exception as exc:
        log(f"Open-Meteo AQI warning ({exc}); reusing cached AQI if available")
        if cached:
            cur_cached = cached.get("current", {})
            aqi = int(cur_cached.get("aqi", 0))
            polls = cur_cached.get("pollutants", [])
            if polls:
                pm25 = float(polls[0].get("concentration", 0.0))

    resp = {
        "id": SYNTHETIC_STATION_ID,
        "coordinates": {
            "latitude": lat,
            "longitude": lon,
        },
        "current": {
            "condition": weather["condition"],
            "temperature": weather["temperature"],
            "humidity": weather["humidity"],
            "pressure": weather["pressure"],
            "wind": {
                "speed": weather["wind_speed"],
                "direction": weather["wind_dir"],
            },
            "aqi": aqi,
            "pollutants": [
                {
                    "pollutantName": "pm25",
                    "concentration": pm25,
                }
            ],
        },
    }

    log(
        f"OK ({weather['source']}): {weather['condition']}, {weather['temperature']}°C, "
        f"hum={weather['humidity']}%, press={weather['pressure']} mmHg, "
        f"wind={weather['wind_speed']} m/s @ {weather['wind_dir']}°, "
        f"AQI={aqi}, PM2.5={pm25} µg/m³"
    )
    save_cache(resp)
    return resp


def main() -> int:
    parser = argparse.ArgumentParser(description="Free weather provider for photo_weather_app v2")
    parser.add_argument("--mode", choices=["clusters", "station"], required=True)
    args = parser.parse_args()

    if args.mode == "clusters":
        sys.stdout.write(json.dumps({"clusters": [{"id": SYNTHETIC_STATION_ID}]}))
        sys.stdout.flush()
        return 0

    try:
        resp = build_station_response()
        sys.stdout.write(json.dumps(resp))
        sys.stdout.flush()
        return 0
    except Exception as exc:
        log(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
