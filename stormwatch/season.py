"""Layer 1: El Nino season, from NOAA CPC's monthly index."""
import requests

RONI_URL = "https://www.cpc.ncep.noaa.gov/data/indices/RONI.ascii.txt"


def parse_index(text):
    """Return (season, year, anomaly) of the latest row of a CPC index file."""
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[1].isdigit():
            try:
                rows.append((parts[0], int(parts[1]), float(parts[-1])))
            except ValueError:
                continue
    if not rows:
        raise ValueError("no index rows found")
    return rows[-1]


def phase(anomaly):
    if anomaly >= 1.5:
        return "strong_el_nino"
    if anomaly >= 1.0:
        return "moderate_el_nino"
    if anomaly >= 0.5:
        return "weak_el_nino"
    if anomaly <= -0.5:
        return "la_nina"
    return "neutral"


def fetch_season(session=None):
    s = session or requests
    r = s.get(RONI_URL, timeout=20)
    r.raise_for_status()
    season, year, anom = parse_index(r.text)
    return {"period": f"{season} {year}", "index": anom, "phase": phase(anom)}
