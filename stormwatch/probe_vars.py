"""Which extra storm ingredients do Open-Meteo's archives keep for each model? Prints one line per model and lead.

Run: python -m stormwatch.probe_vars"""
import time

import requests

from .replay import AIRPORT, DAY1_MODELS, HIST_URL, MODELS, PREV_URL

EXTRA = ["convective_inhibition", "wind_speed_500hPa", "wind_direction_500hPa", "wind_speed_850hPa",
         "wind_direction_850hPa", "dew_point_850hPa", "relative_humidity_700hPa", "temperature_500hPa",
         "temperature_850hPa", "total_column_integrated_water_vapour", "wind_speed_10m", "wind_direction_10m",
         "boundary_layer_height", "freezing_level_height"]


def probe(model, lead, session):
    found = {}
    for v in EXTRA:                      # one at a time: an unknown variable fails the whole request
        name = v if lead == "short" else v + "_previous_day1"
        params = {"latitude": AIRPORT["lat"], "longitude": AIRPORT["lon"], "timezone": "UTC", "models": model,
                  "start_date": "2024-01-10", "end_date": "2024-01-12", "hourly": name}
        for _ in range(3):
            r = session.get(HIST_URL if lead == "short" else PREV_URL, params=params, timeout=60)
            if r.status_code != 429:
                break
            time.sleep(30)
        if r.ok:
            vals = r.json().get("hourly", {}).get(name) or []
            found[v] = sum(x is not None for x in vals)
        else:
            found[v] = "error"
    return found


def main():
    s = requests.Session()
    for lead in ("short", "day1"):
        for m in MODELS + (DAY1_MODELS if lead == "day1" else []):
            f = probe(m, lead, s)
            ok = [v for v, n in f.items() if isinstance(n, int) and n > 0]
            print(f"::notice title={lead} {m}::has {', '.join(ok) or 'none'}")


if __name__ == "__main__":
    main()
