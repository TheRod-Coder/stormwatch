"""Hourly rain at INUMET's automatic stations in Uruguay (free, no key, Uruguay's open data licence, DAG).

Rain falling now at stations to the west and north says a storm is really on its way, not just forecast. In the 2023-2026
replay it improved the predictor's next 12 hours on top of the satellite and the 4 km model. The stations'
moisture, pressure and wind were tested too and added nothing more.

One JSON file per variable and year, refreshed within the hour. These are raw sensor readings, not checked by INUMET.

History for training: python -m stormwatch.inumet --out results"""
import argparse
import gzip
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

URL = "https://www.inumet.gub.uy/reportes/datos_abiertos/27/{year}.mch"      # 27: hourly rain, mm
STATIONS = ("Colonia", "Mercedes", "Paso de los Toros", "Salto", "Artigas", "Rocha")      # those with history since 2022
HOURS = 3                                # rain is added up over this many hours
REFRESH = timedelta(minutes=60)          # live: a new reading comes every hour
TOO_OLD = timedelta(hours=3)
FMT = "%Y-%m-%dT%H:%M"
LOCAL = ZoneInfo("America/Montevideo")


def parse(payload):
    """{station: {hour in UTC, like 2026-12-22T21:00: mm}}"""
    obs = payload["observaciones"][0]
    hours = [datetime.fromisoformat(payload["fechas"][i].replace("Z", "+00:00")).astimezone(timezone.utc).strftime(FMT)
             for i in obs["iFechas"]]
    return {s["displayName"]: {h: v for h, v in zip(hours, row) if isinstance(v, (int, float))}
            for s, row in zip(payload["estaciones"], obs["datos"]) if s["displayName"] in STATIONS}


def fetch_years(years, session):
    out = {}
    for year in years:
        r = session.get(URL.format(year=year), timeout=30, headers={"User-Agent": "stormwatch"})
        r.raise_for_status()
        for station, series in parse(r.json()).items():
            out.setdefault(station, {}).update(series)
    return out


def recent_rain(series, last):
    """mm per station in the HOURS readings up to `last`. None if no station reported at all."""
    stamps = [(last - timedelta(hours=h)).strftime(FMT) for h in range(HOURS)]
    if not any(s in series.get(st, {}) for st in STATIONS for s in stamps):
        return None
    return {st: round(sum(series.get(st, {}).get(s, 0) for s in stamps), 1) for st in STATIONS}


def rain_inputs(rain):
    """Predictor inputs, about 0 to 1."""
    return {f"inumet_rain_{st.split()[0].lower()}": math.log1p(max(rain.get(st, 0), 0)) / 3 for st in STATIONS}


def fetch_inumet(cfg=None, now=None, session=None, previous=None):
    """previous: the last published block, reused until a newer reading is due or while the site is down."""
    now = now or datetime.now(timezone.utc)
    age = now - datetime.fromisoformat(previous["at"]) if previous else None
    if previous and age < REFRESH:
        return previous
    try:
        years = sorted({t.astimezone(LOCAL).year for t in (now - timedelta(hours=HOURS + 3), now)})
        series = fetch_years(years, session or requests.Session())
        stamps = [s for v in series.values() for s in v if s <= now.strftime(FMT)]
        if not stamps:
            raise RuntimeError("no readings")
        last = datetime.strptime(max(stamps), FMT).replace(tzinfo=timezone.utc)
        if now - last > TOO_OLD:
            raise RuntimeError("readings are old")
        return {"at": last.isoformat(), "rain_3h_mm": recent_rain(series, last)}
    except (requests.RequestException, ValueError, KeyError, RuntimeError):
        if previous and age <= TOO_OLD:
            return previous
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description="Save INUMET's hourly rain readings since 2022")
    ap.add_argument("--start", type=int, default=2022)
    ap.add_argument("--out", type=Path, default=Path("results"))
    args = ap.parse_args(argv)
    series = fetch_years(range(args.start, datetime.now(LOCAL).year + 1), requests.Session())
    missing = [s for s in STATIONS if s not in series]
    if missing:
        raise SystemExit(f"stations missing from INUMET's files: {', '.join(missing)}")
    (args.out / "inumet.json.gz").write_bytes(gzip.compress(json.dumps(series, sort_keys=True).encode()))
    print({k: (len(v), max(v)) for k, v in series.items()})


if __name__ == "__main__":
    main()
