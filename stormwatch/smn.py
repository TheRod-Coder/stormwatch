"""Argentina's national weather service (SMN) official warnings, from its public CAP feed.

Unofficial way in: the feed works without a key, but it isn't documented and has changed before,
so a failure here is reported and the other sources carry on. Licence CC BY 4.0 (credit SMN)."""
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

from .geo import distance_km

INDEX_URL = "https://ssl.smn.gob.ar/CAP/AR.php"
CAP_NS = "{urn:oasis:names:tc:emergency:cap:1.2}"
STORM_WORDS = ("tormenta", "granizo", "viento", "lluvia", "thunder", "storm")
LEVELS = {"Extreme": "red", "Severe": "orange", "Moderate": "yellow", "Minor": "yellow"}


def cap_links(index_xml):
    """Links to CAP documents in the RSS index."""
    links = re.findall(r"https?://[^\s<>\"']+/CAP/[^\s<>\"']+\.xml", index_xml)
    return list(dict.fromkeys(links))


def polygon_centre(text):
    pts = [tuple(map(float, p.split(","))) for p in text.split() if "," in p]
    if not pts:
        return None
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def expired(info, now):
    text = info.findtext(CAP_NS + "expires")
    try:
        return text is not None and datetime.fromisoformat(text) < now
    except ValueError:
        return False


def parse_cap(xml_text, cfg, now=None):
    """Storm-related, unexpired warnings in this CAP document whose area lies within reach of home."""
    now = now or datetime.now(timezone.utc)
    root = ET.fromstring(xml_text.lstrip())
    out = []
    for info in root.iter(CAP_NS + "info"):
        event = (info.findtext(CAP_NS + "event") or "").strip()
        if not any(w in event.lower() for w in STORM_WORDS) or expired(info, now):
            continue
        severity = info.findtext(CAP_NS + "severity") or ""
        for area in info.iter(CAP_NS + "area"):
            centres = [polygon_centre(p.text or "") for p in area.iter(CAP_NS + "polygon")]
            centres = [c for c in centres if c]
            if not centres:
                continue
            dist = min(distance_km(cfg.lat, cfg.lon, c[0], c[1]) for c in centres)
            if dist <= cfg.smn_max_km:
                out.append({"phenomenon": event.capitalize(), "level": LEVELS.get(severity, severity.lower() or "?"),
                            "area": (area.findtext(CAP_NS + "areaDesc") or "").strip(),
                            "distance_km": round(dist),
                            "expires": info.findtext(CAP_NS + "expires")})
    return out


def fetch_smn(cfg, session=None):
    s = session or requests.Session()
    r = s.get(INDEX_URL, timeout=30)
    r.raise_for_status()
    links = cap_links(r.text)[:cfg.smn_max_docs]

    def get(url):
        try:
            d = s.get(url, timeout=30)
            d.raise_for_status()
            return parse_cap(d.text, cfg)
        except (requests.RequestException, ET.ParseError):
            return []
    with ThreadPoolExecutor(max_workers=4) as pool:
        alerts = [a for doc in pool.map(get, links) for a in doc]
    seen, unique = set(), []
    for a in sorted(alerts, key=lambda a: a["distance_km"]):
        key = (a["phenomenon"], a["area"])
        if key not in seen:
            seen.add(key)
            unique.append(a)
    return {"documents": len(links), "alerts": unique}
