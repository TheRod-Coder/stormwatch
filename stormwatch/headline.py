"""What a warning or imminent alert says on the phone: what to do and when the storm is due, nothing else.

The full outlook (assess.py) lists every storm and source, which is confusing on a lock screen: on Dec 30 2026 an
"imminent" alert showed the arrival time of a second storm, 316 km away, because the near one had none yet.
Here a time is always tied to its own storm, and a storm without an arrival time says so."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .assess import SPANISH_DIRECTIONS, day_time, decimal
from .geo import compass


def clock(t, tz):
    """Local time to the nearest quarter hour: arrival times are not more exact than that."""
    t = t.astimezone(tz)
    t = t.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=round((t.minute + t.second / 60) / 15) * 15)
    return f"{t:%H:%M}"


def storm_starts(sources, cfg, now, tz):
    """When each forecast source has its first storm, for sources that expect one within 12 h."""
    out = []
    ing = sources.get("ingredients")
    out += [w["start"] for w in (ing or {}).get("windows", []) if w["models"]][:1]
    mo = sources.get("metoffice")
    out += [datetime.fromisoformat(w["start"]) for w in (mo or {}).get("windows") or []
            if w["chance"] >= cfg.metoffice_chance][:1]
    out = [t if t.tzinfo else t.replace(tzinfo=tz) for t in out]
    return [t for t in out if t < now + timedelta(hours=12)]


def heads_up(chance, sources, cfg, lang="en", now=None):
    """(title, lines) for the day-before heads-up."""
    es = lang == "es"
    tr = lambda en, sp: sp if es else en
    tz = ZoneInfo(cfg.timezone)
    now = now or datetime.now(timezone.utc)
    nice = lambda t: day_time((t.astimezone(tz) + timedelta(minutes=30)).replace(minute=0), lang)     # to the hour
    a, b = nice(now + timedelta(hours=12)), nice(now + timedelta(hours=36))
    likely = chance >= 0.5
    lines = [tr(f"Storm {'likely' if likely else 'possible'} ({chance:.0%} chance) between {a} and {b}.",
                f"Tormenta {'probable' if likely else 'posible'} ({chance:.0%} de probabilidad) entre el {a} y el {b}.")]
    starts = [w["start"] if w["start"].tzinfo else w["start"].replace(tzinfo=tz)
              for w in (sources.get("ingredients") or {}).get("windows", []) if w["models"]]
    starts = [t for t in starts if now + timedelta(hours=12) <= t < now + timedelta(hours=36)]
    if starts:
        lines.append(tr(f"Forecasts put it from about {nice(min(starts))}.",
                        f"Los pronósticos la marcan desde el {nice(min(starts))} aprox."))
    lines.append(tr("If it still looks that way within 12 hours of it, you'll get a STORM WARNING.",
                    "Si se mantiene, vas a recibir un AVISO DE TORMENTA cuando falten 12 horas o menos."))
    return tr("STORM HEADS-UP: plan ahead for your dog", "TORMENTA A LA VISTA: planificá para tu perro"), lines


def headline(level, sources, cfg, lang="en", now=None):
    """(title, lines) for a warning or imminent alert; None for the other levels, which keep the general text."""
    if level not in ("warning", "imminent"):
        return None
    es = lang == "es"
    tr = lambda en, sp: sp if es else en
    tz = ZoneInfo(cfg.timezone)
    now = now or datetime.now(timezone.utc)
    light = sources.get("lightning") or {}
    storms = sorted(light.get("storms") or [], key=lambda s: s["nearest_km"])
    dirn = lambda d: SPANISH_DIRECTIONS.get(d, d) if es else d
    where = lambda s: f"{s['nearest_km']:.0f} km {tr('', 'al ')}{dirn(compass(s['direction']))}"

    def due(h):
        if h < 0.25:
            return tr("due any minute now", "llega en cualquier momento")
        at = clock(now + timedelta(hours=h), tz)
        long = tr(f"{h:.1f} h", f"{decimal(round(h, 1), True)} h")
        short = f"{max(round(h * 12) * 5, 15)} min"
        return tr(f"due around {at}, in about ", f"llegaría cerca de las {at}, en unos " if h < 1 else
                  f"llegaría cerca de las {at}, en unas ") + (short if h < 1 else long)

    def no_time(s):
        """A storm without an arrival time, and how close it may pass when its path is known."""
        km = s.get("path_km")
        if km is None:
            return tr("no arrival time yet", "todavía sin hora de llegada")
        if km < s["nearest_km"] - 5:
            return tr(f"no arrival time yet, but it may pass about {km:.0f} km from you",
                      f"todavía sin hora de llegada, pero podría pasar a unos {km:.0f} km")
        return tr("not heading toward you for now", "por ahora no viene hacia acá")

    timed = sorted((s for s in storms if s["eta_hours"] is not None), key=lambda s: s["eta_hours"])
    nearest = storms[0] if storms else None
    lines = []

    if level == "imminent":
        overhead = nearest is not None and nearest["nearest_km"] <= cfg.overhead_km
        # A storm further out only belongs here when it is due soon too.
        first = timed[0] if timed and timed[0]["eta_hours"] <= cfg.path_hours else None
        if overhead:
            title = tr("STORM IMMINENT: storm overhead or very close", "TORMENTA INMINENTE: encima o muy cerca")
            lines.append(tr(f"Lightning {where(nearest)} of you now.", f"Rayos a {where(nearest)} ahora."))
        else:
            within_hour = first is not None and first["eta_hours"] <= 1
            title = tr("STORM IMMINENT: due within the hour", "TORMENTA INMINENTE: llega en menos de una hora") \
                if within_hour else tr("STORM IMMINENT: storm close by", "TORMENTA INMINENTE: tormenta muy cerca")
            strike = light.get("nearest_strike")
            if strike and (nearest is None or strike["km"] < nearest["nearest_km"] - 5):
                lines.append(tr(f"Closest lightning: {strike['km']} km {strike['direction']}, "
                                f"{strike['minutes_ago']} min ago.",
                                f"Rayo más cercano: {strike['km']} km al {dirn(strike['direction'])}, "
                                f"hace {strike['minutes_ago']} min."))
            if nearest is not None:
                timing = due(nearest["eta_hours"]) if nearest["eta_hours"] is not None else no_time(nearest)
                lines.append(tr(f"Nearest storm: {where(nearest)}, {timing}.",
                                f"Tormenta más cercana: {where(nearest)}, {timing}."))
            if first is not None and first is not nearest and (
                    nearest["eta_hours"] is None or first["eta_hours"] < nearest["eta_hours"]):
                lines.append(tr(f"Another storm: {where(first)}, {due(first['eta_hours'])}.",
                                f"Otra tormenta: {where(first)}, {due(first['eta_hours'])}."))
            if first is None and (nearest is None or nearest["eta_hours"] is None):
                lines.append(tr("Lightning is growing close by: a storm may reach you within 2 h.",
                                "Los rayos aumentan cerca: una tormenta podría llegar en menos de 2 h."))
        return title, lines

    title = tr("STORM WARNING: time to prepare your dog", "AVISO DE TORMENTA: hora de preparar a tu perro")
    chance = ((sources.get("predictor") or {}).get("next12") or {}).get("chance")
    pct = "" if chance is None else tr(f" ({chance:.0%} chance)", f" ({chance:.0%} de probabilidad)")
    # The app warns from a 15% chance on purpose, so it only says "likely" when that is true.
    if chance is None or chance >= 0.5:
        lines.append(tr(f"Storm likely in the next 12 hours{pct}.", f"Tormenta probable en las próximas 12 horas{pct}."))
    else:
        lines.append(tr(f"A storm is possible in the next 12 hours{pct}.",
                        f"Posible tormenta en las próximas 12 horas{pct}."))
    first = timed[0] if timed and timed[0]["eta_hours"] <= 12 else None
    if first is not None:
        coming = tr(f"{'Storm' if nearest is first else 'Another storm'} on its way: {where(first)}, {due(first['eta_hours'])}.",
                    f"{'Tormenta' if nearest is first else 'Otra tormenta'} en camino: {where(first)}, {due(first['eta_hours'])}.")
        if nearest is first:
            lines.append(coming)
        else:
            timing = due(nearest["eta_hours"]) if nearest["eta_hours"] is not None else no_time(nearest)
            close = tr(f"Nearest storm: {where(nearest)}, {timing}.", f"Tormenta más cercana: {where(nearest)}, {timing}.")
            # A close storm that may still turn this way comes before a later one; one that is leaving comes after.
            leaving = nearest["eta_hours"] is None and nearest.get("path_km") is not None \
                and nearest["path_km"] >= nearest["nearest_km"] - 5
            lines += [coming, close] if leaving else [close, coming]
    else:
        starts = storm_starts(sources, cfg, now, tz)
        if starts and min(starts) > now:
            at = clock(min(starts), tz)
            lines.append(tr(f"Forecasts put it from about {at}.", f"Los pronósticos la marcan desde las {at} aprox."))
        elif starts:
            lines.append(tr("Forecasts say it could start at any time.",
                            "Según los pronósticos, podría empezar en cualquier momento."))
        else:
            lines.append(tr("No arrival time yet.", "Todavía sin hora de llegada."))
        if nearest is not None:
            lines.append(tr(f"Nearest storm now: {where(nearest)}, {no_time(nearest)}.",
                            f"Tormenta más cercana ahora: {where(nearest)}, {no_time(nearest)}.")
                         if nearest["eta_hours"] is None else
                         tr(f"Nearest storm now: {where(nearest)}, {due(nearest['eta_hours'])}.",
                            f"Tormenta más cercana ahora: {where(nearest)}, {due(nearest['eta_hours'])}."))
    return title, lines
