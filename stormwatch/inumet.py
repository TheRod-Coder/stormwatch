"""Hourly readings from INUMET's automatic stations in Uruguay (free, open data licence of Uruguay, DAG).

One JSON file per variable and year, no key. This year's files are refreshed within the hour. The history back to
2022 is complete enough for training. The readings are raw sensor values, not checked by INUMET.

History for training: python -m stormwatch.inumet --out results"""
import argparse
import gzip
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

URL = "https://www.inumet.gub.uy/reportes/datos_abiertos/{folder}/{year}.mch"
FOLDERS = {"temp": 25, "rain": 27, "hpa": 28, "wind_dir": 29, "wind_kmh": 30, "humidity": 31}


def parse(payload):
    """{station: {hour in UTC, like 2026-12-22T21:00: value}}"""
    obs = payload["observaciones"][0]
    hours = [datetime.fromisoformat(payload["fechas"][i].replace("Z", "+00:00")).astimezone(timezone.utc)
             .strftime("%Y-%m-%dT%H:%M") for i in obs["iFechas"]]
    return {s["displayName"]: {h: v for h, v in zip(hours, row) if v is not None}
            for s, row in zip(payload["estaciones"], obs["datos"])}


def fetch_year(name, year, session):
    r = session.get(URL.format(folder=FOLDERS[name], year=year), timeout=60)
    r.raise_for_status()
    return parse(r.json())


def main(argv=None):
    ap = argparse.ArgumentParser(description="Save INUMET's hourly station readings since 2022")
    ap.add_argument("--start", type=int, default=2022)
    ap.add_argument("--out", type=Path, default=Path("results"))
    args = ap.parse_args(argv)
    s, out = requests.Session(), {}
    s.headers["User-Agent"] = "stormwatch"
    for name in FOLDERS:
        for year in range(args.start, datetime.now(timezone.utc).year + 1):
            for station, series in fetch_year(name, year, s).items():
                out.setdefault(name, {}).setdefault(station, {}).update(series)
        print(name, {k: (len(v), max(v, default="-")) for k, v in out[name].items()}, flush=True)
    (args.out / "inumet.json.gz").write_bytes(gzip.compress(json.dumps(out, sort_keys=True).encode()))


if __name__ == "__main__":
    main()
