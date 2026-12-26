"""Combine the three layers into one alert level and a short message."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .geo import compass
from .weather import max_gust, rain_3h

LEVELS = ["clear", "watch", "warning", "imminent"]
MODEL_NAMES = {"ecmwf_ifs025": "ECMWF", "gfs_seamless": "GFS", "icon_seamless": "ICON",
               "meteofrance_arpege_world": "Météo-France"}
PHASE_NAMES = {
    "strong_el_nino": "strong El Nino", "moderate_el_nino": "moderate El Nino",
    "weak_el_nino": "weak El Nino", "neutral": "neutral", "la_nina": "La Nina",
}

SPANISH_PHASES = {
    "strong_el_nino": "El Niño fuerte", "moderate_el_nino": "El Niño moderado",
    "weak_el_nino": "El Niño débil", "neutral": "neutral", "la_nina": "La Niña",
}
SPANISH_DIRECTIONS = {
    "north": "norte", "northeast": "noreste", "east": "este", "southeast": "sureste",
    "south": "sur", "southwest": "suroeste", "west": "oeste", "northwest": "noroeste",
}
SPANISH_COLORS = {"red": "roja", "orange": "naranja", "yellow": "amarilla"}
SPANISH_DAYS = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


def day_time(t, lang="en"):
    """Short local day and time, like "Sat 14:00" or "sáb 14:00"."""
    day = SPANISH_DAYS[t.weekday()] if lang == "es" else t.strftime("%a")
    return f"{day} {t:%H:%M}"


def decimal(x, es):
    """Spanish writes 1,5 where English writes 1.5."""
    text = f"{x:.1f}" if isinstance(x, float) else str(x)
    return text.replace(".", ",") if es else text


def threshold_for(season, cfg):
    if not season:
        return cfg.base_threshold
    return cfg.season_thresholds.get(season["phase"], cfg.base_threshold)


def assess(season, forecast, lightning, cfg, now_local=None, ingredients=None, upstream=None,
           satellite=None, smn=None, weather=None, metoffice=None, predictor=None, lang="en"):
    """lang "es" writes the same lines in Spanish (Río de la Plata usage). The level never depends on it."""
    es = lang == "es"
    tr = lambda en, sp: sp if es else en
    tz = ZoneInfo(cfg.timezone)
    local = lambda t: t if t.tzinfo is None else t.astimezone(tz)    # ensemble times are already local
    when = lambda t: day_time(local(t), lang)
    dirn = lambda d: SPANISH_DIRECTIONS.get(d, d) if es else d
    pct = lambda x: f"{x:.0%}"
    level, lines = "clear", []
    raise_to = lambda new: LEVELS[max(LEVELS.index(level), LEVELS.index(new))]
    # Forecast models alone often promise storms that miss Montevideo (Dec 19-20 2026). When Stormwatch's own
    # predictor, which learned from 2023-2026 storms, is below its alert level for the next 12 h, a model-only
    # "storm within 12 h" is shown as a watch, not a warning. At or above that level it raises a warning by itself,
    # because storms that grow within hours are often missed by every single model (Dec 21 2026).
    p12 = (predictor or {}).get("next12")
    doubt = bool(p12 and p12.get("chance") is not None and p12["chance"] < p12["alert_at"])
    soon = lambda: "watch" if doubt else "warning"
    own = bool(p12 and p12.get("chance") is not None and not doubt)
    if own:
        level = raise_to("warning")
        lines.append(tr(f"Stormwatch's own forecast: {pct(p12['chance'])} chance of a storm in the next 12 h "
                        f"(it warns from {pct(p12['alert_at'])}).",
                        f"Pronóstico propio de Stormwatch: {pct(p12['chance'])} de probabilidad de tormenta en las "
                        f"próximas 12 h (avisa desde {pct(p12['alert_at'])})."))
    thr = threshold_for(season, cfg)

    if season:
        elevated = season["phase"].endswith("el_nino") and season["phase"] != "weak_el_nino"
        phase = (SPANISH_PHASES if es else PHASE_NAMES)[season["phase"]]
        idx_es = f"{season['index']:+.2f}".replace(".", ",")
        lines.append(tr(
            f"Season: {phase} (index {season['index']:+.2f}, {season['period']}). "
            f"Storm season risk {'elevated' if elevated else 'normal'}; warning at {thr:.0%} of runs.",
            f"Temporada: {phase} (índice {idx_es}, {season['period']}). "
            f"Riesgo de tormentas {'elevado' if elevated else 'normal'}; aviso con {pct(thr)} de las corridas."))
    else:
        lines.append(tr("Season: El Nino data unavailable; using the normal threshold.",
                        "Temporada: sin datos de El Niño; se usa el umbral normal."))

    if forecast:
        windows = forecast["windows"]
        top = max(windows, key=lambda w: w["probability"], default=None)
        first_hit = next((w for w in windows if w["probability"] >= thr), None)
        if first_hit:
            hours_ahead = (first_hit["start"] - windows[0]["start"]).total_seconds() / 3600
            level = raise_to(soon() if hours_ahead <= 12 else "watch")
            lines.append(tr(
                f"Next 48 h: {first_hit['probability']:.0%} of {forecast['runs']} runs show storms "
                f"{when(first_hit['start'])} to {local(first_hit['end']):%H:%M}.",
                f"Próximas 48 h: {pct(first_hit['probability'])} de {forecast['runs']} corridas muestran tormentas "
                f"el {when(first_hit['start'])} a {local(first_hit['end']):%H:%M}."))
        elif top:
            lines.append(tr(
                f"Next 48 h: no window reaches {thr:.0%}. Highest is {top['probability']:.0%} "
                f"({when(top['start'])}).",
                f"Próximas 48 h: ningún período llega a {pct(thr)}. El más alto es {pct(top['probability'])} "
                f"({when(top['start'])})."))
    else:
        lines.append(tr("Next 48 h: forecast data unavailable.", "Próximas 48 h: sin datos de pronóstico."))

    if ingredients:
        hits = [w for w in ingredients["windows"] if w["models"]]
        if hits:
            first = hits[0]
            hours_ahead = (first["start"] - datetime.now(timezone.utc)).total_seconds() / 3600
            level = raise_to(soon() if hours_ahead < 12 else "watch")
            names = ", ".join(MODEL_NAMES.get(m, m) for m in first["models"])
            one = len(first["models"]) == 1
            lines.append(tr(
                f"Storm ingredients: {names} {'signals' if one else 'signal'} a storm from {when(first['start'])}.",
                f"Ingredientes de tormenta: {names} {'marca' if one else 'marcan'} tormenta desde el "
                f"{when(first['start'])}."))
        else:
            lines.append(tr("Storm ingredients: no model signals a storm in the next 48 h.",
                            "Ingredientes de tormenta: ningún modelo marca tormenta en las próximas 48 h."))

    if lightning:
        storms = lightning["storms"]
        if not storms:
            lines.append(tr(f"Storms on their way: no lightning within {cfg.watch_radius_km:.0f} km.",
                            f"Tormentas en camino: no hay rayos a menos de {cfg.watch_radius_km:.0f} km."))
        for s in storms[:3]:
            where = f"{s['nearest_km']:.0f} km {tr('', 'al ')}{dirn(compass(s['direction']))}"
            if s["nearest_km"] <= cfg.overhead_km:
                level = raise_to("imminent")
                lines.append(tr(
                    f"Lightning overhead or very close ({where}, {s['flashes']} flashes in {cfg.recent_minutes} min).",
                    f"Rayos encima o muy cerca ({where}, {s['flashes']} rayos en {cfg.recent_minutes} min)."))
            elif s["eta_hours"] is not None:
                eta = s["eta_hours"]      # shown here; the rules below decide what raises the level
                lines.append(tr(
                    f"Storm {where}, approaching at about {s['closing_kmh']:.0f} km/h, arrival in about {eta:.1f} h.",
                    f"Tormenta a {where}, se acerca a unos {s['closing_kmh']:.0f} km/h, llegaría en unas "
                    f"{decimal(eta, es)} h."))
            else:
                known = s["speed_kmh"] is not None
                lines.append(tr(
                    f"Storm {where}, {'moving away or sideways' if known else 'motion unknown yet'}.",
                    f"Tormenta a {where}, {'se aleja o pasa de costado' if known else 'todavía sin rumbo claro'}."))
        # With steering winds we know each storm's path. In a 2023-2026 replay (results/steering.md), checking it cut
        # about 8 false alerts a year and caught as many storms.
        path = lightning.get("path")
        misses = path is not None and (path["km"] is None or path["km"] > cfg.path_km)
        if path and path["eta_hours"] is not None and path["eta_hours"] <= cfg.path_hours and level != "imminent":
            level = raise_to("warning")
            lines.append(tr(f"A storm's path reaches you within about {max(path['eta_hours'], 0.1):.1f} h.",
                            f"Por su rumbo, una tormenta te alcanzaría en unas {decimal(max(path['eta_hours'], 0.1), es)} h."))
        g = lightning.get("growth")
        if g:
            (near_km, far_km), (n_near, n_far), (b_near, b_far) = g["km"], g["now"], g["before"]
            min_near, min_far = cfg.growth_min_flashes
            if n_near >= min_near and n_near > b_near:
                level = raise_to("imminent")
                lines.append(tr(f"Lightning within {near_km} km is growing ({b_near} → {n_near} flashes in "
                                f"{cfg.recent_minutes} min): a storm may reach you within 2 h.",
                                f"Los rayos a menos de {near_km} km aumentan ({b_near} → {n_near} en "
                                f"{cfg.recent_minutes} min): una tormenta podría llegar en menos de 2 h."))
            elif n_far >= min_far and n_far > b_far and misses:
                lines.append(tr(f"Lightning within {far_km} km is growing, but no storm is on a path near you for now.",
                                f"Los rayos a menos de {far_km} km aumentan, pero por ahora ninguna tormenta viene hacia acá."))
            elif n_far >= min_far and n_far > b_far:
                level = raise_to("warning")
                lines.append(tr(f"Lightning within {far_km} km is growing ({b_far} → {n_far} flashes in "
                                f"{cfg.recent_minutes} min).",
                                f"Los rayos a menos de {far_km} km aumentan ({b_far} → {n_far} en "
                                f"{cfg.recent_minutes} min)."))
    else:
        lines.append(tr("Storms on their way: lightning data unavailable.",
                        "Tormentas en camino: sin datos de rayos."))

    if upstream:
        stations = upstream["stations"]
        stormy = [x for x in stations if x["thunder_minutes_ago"] is not None
                  and x["distance_km"] <= cfg.upstream_max_km and x["station"] != "SUMU"]
        home = next((x for x in stations if x["station"] == "SUMU"), None)
        likely = [x for x in stormy if cfg.upstream_odds.get(x["station"], 0) >= cfg.upstream_min_odds]
        place = lambda x: f"{x['name']} ({x['distance_km']} km {tr('', 'al ')}{dirn(x['direction'])})"
        if likely:
            level = raise_to("watch")
            x = max(likely, key=lambda x: cfg.upstream_odds[x["station"]])
            odds = cfg.upstream_odds[x["station"]]
            lines.append(tr(
                f"Upstream: thunder at {place(x)} {x['thunder_minutes_ago']} min ago. In past years, {odds:.0%} "
                f"of storms there reached Montevideo within 12 h.",
                f"Aeropuertos de la región: truenos en {place(x)} hace {x['thunder_minutes_ago']} min. En años anteriores, "
                f"el {pct(odds)} de las tormentas de ahí llegó a Montevideo en menos de 12 h."))
        others = [x for x in stormy if x not in likely]
        if others:
            listed = ", ".join(place(x) for x in others[:3])
            lines.append(tr(f"Thunder also at {listed}, which rarely reaches Montevideo.",
                            f"También truenos en {listed}, que rara vez llegan a Montevideo."))
        if home and ((home["pressure_1h"] is not None and home["pressure_1h"] <= cfg.pressure_drop_1h)
                     or (home["pressure_3h"] is not None and home["pressure_3h"] <= cfg.pressure_drop_3h)):
            level = raise_to("watch")
            lines.append(tr(
                f"Pressure at Carrasco is falling fast ({home['pressure_1h']} hPa in 1 h, "
                f"{home['pressure_3h']} hPa in 3 h).",
                f"La presión en Carrasco baja rápido ({decimal(home['pressure_1h'], es)} hPa en 1 h, "
                f"{decimal(home['pressure_3h'], es)} hPa en 3 h)."))
        gusty = [x for x in stations if x["max_gust_kt"] and x["max_gust_kt"] >= cfg.gust_kt
                 and x["distance_km"] <= cfg.upstream_max_km]
        if gusty:
            g = max(gusty, key=lambda x: x["max_gust_kt"])
            lines.append(tr(f"Strong gusts at {g['name']}: {g['max_gust_kt'] * 1.852:.0f} km/h.",
                            f"Rachas fuertes en {g['name']}: {g['max_gust_kt'] * 1.852:.0f} km/h."))
        if not stormy and not gusty:
            lines.append(tr("Upstream airports: no thunder or strong gusts reported.",
                            "Aeropuertos de la región: sin truenos ni rachas fuertes."))

    if satellite:
        near = [x for x in satellite["storms"] if x["distance_km"] <= cfg.satellite_near_km]
        if near:
            first = near[0]
            level = raise_to("watch")
            n = len(near)
            lines.append(tr(
                f"Satellite: storm clouds building {first['distance_km']} km {first['direction']} "
                f"(tops {first['coldest_c']} C, {n} area{'s' if n > 1 else ''} "
                f"within {cfg.satellite_near_km:.0f} km). Experimental.",
                f"Satélite: nubes de tormenta creciendo a {first['distance_km']} km al {dirn(first['direction'])} "
                f"(topes a {first['coldest_c']} °C, {n} zona{'s' if n > 1 else ''} "
                f"a menos de {cfg.satellite_near_km:.0f} km). Experimental."))
        else:
            lines.append(tr(f"Satellite: no fast-growing storm clouds within {cfg.satellite_near_km:.0f} km.",
                            f"Satélite: no hay nubes de tormenta creciendo rápido a menos de "
                            f"{cfg.satellite_near_km:.0f} km."))

    if metoffice and metoffice.get("windows"):
        ws = metoffice["windows"]
        hit = next((w for w in ws if w["chance"] >= cfg.metoffice_chance), None)
        if hit:
            start = datetime.fromisoformat(hit["start"])
            hours_ahead = (start - datetime.now(timezone.utc)).total_seconds() / 3600
            level = raise_to(soon() if hours_ahead < 12 else "watch")
            lines.append(tr(f"Met Office: {pct(hit['chance'])} chance of lightning {when(start)} to "
                            f"{local(datetime.fromisoformat(hit['end'])):%H:%M}.",
                            f"Met Office: {pct(hit['chance'])} de probabilidad de rayos el {when(start)} a "
                            f"{local(datetime.fromisoformat(hit['end'])):%H:%M}."))
        else:
            top = max(ws, key=lambda w: w["chance"])
            lines.append(tr(f"Met Office: lightning chance stays under {pct(cfg.metoffice_chance)} "
                            f"(highest {pct(top['chance'])}, {when(datetime.fromisoformat(top['start']))}).",
                            f"Met Office: la probabilidad de rayos no llega a {pct(cfg.metoffice_chance)} "
                            f"(máxima {pct(top['chance'])}, {when(datetime.fromisoformat(top['start']))})."))

    if smn:
        if smn["alerts"]:
            a = smn["alerts"][0]
            level = raise_to("watch")
            more = len(smn["alerts"]) > 1
            if es:
                where = a["area"].title() or f"una zona a {a['distance_km']} km"
                color = SPANISH_COLORS.get(a["level"], a["level"])
                lines.append(f"SMN Argentina: alerta {color} por {a['phenomenon'].lower()} en {where}"
                             f"{' y otras zonas' if more else ''}.")
            else:
                where = a["area"].title() or f"an area {a['distance_km']} km away"
                lines.append(f"Argentina SMN: {a['level']} alert for {a['phenomenon'].lower()} in {where}"
                             f"{' and more' if more else ''}.")
        else:
            lines.append(tr("Argentina SMN: no storm alerts near the Río de la Plata.",
                            "SMN Argentina: sin alertas de tormenta cerca del Río de la Plata."))

    if weather:
        now = datetime.now(timezone.utc)
        gust, at = max_gust(weather["hours"], now, cfg.wind_within_h)
        if gust is not None and gust >= cfg.wind_gust_kmh:
            level = raise_to("watch")
            lines.append(tr(f"Wind: gusts up to {gust} km/h around {when(at)}.",
                            f"Viento: rachas de hasta {gust} km/h alrededor del {when(at)}."))
        elif gust is not None:
            lines.append(tr(f"Wind: gusts up to {gust} km/h in the next {cfg.wind_within_h} h.",
                            f"Viento: rachas de hasta {gust} km/h en las próximas {cfg.wind_within_h} h."))
        mm, at = rain_3h(weather["hours"], now, cfg.heavy_rain_within_h)
        if mm >= cfg.heavy_rain_3h_mm:
            level = raise_to("watch")
            lines.append(tr(f"Heavy rain: about {mm:.0f} mm in 3 h from {when(at)}.",
                            f"Lluvia fuerte: unos {mm:.0f} mm en 3 h desde el {when(at)}."))
        calm = weather.get("calm")
        if calm:
            lines.append(calm_line(calm, tz, lang))

    if doubt and level in ("watch", "warning"):
        lines.append(tr(f"Stormwatch's own forecast is {pct(p12['chance'])} for the next 12 h, under its "
                        f"{pct(p12['alert_at'])} alert level, so model-only storms count as a watch.",
                        f"El pronóstico propio de Stormwatch da {pct(p12['chance'])} para las próximas 12 h, bajo "
                        f"su nivel de alerta de {pct(p12['alert_at'])}, así que las tormentas solo de modelos "
                        f"cuentan como vigilancia."))
    return {"level": level, "lines": [x for x in lines if x]}     # an empty line must never stop an alert


def calm_line(calm, tz, lang="en"):
    es = lang == "es"
    fmt = lambda t: day_time(t.astimezone(tz), lang)
    if calm["now"]:
        if calm["open_ended"]:
            return "Calma por las próximas 48 h." if es else "Calm for the next 48 h."
        return f"Calma ahora, hasta el {fmt(calm['until'])} aprox." if es else f"Calm now, until about {fmt(calm['until'])}."
    if calm["next_start"]:
        if es:
            end = "" if calm["open_ended"] else f" al {fmt(calm['next_end'])}"
            return f"Ahora no hay calma. Próximo rato de calma: {fmt(calm['next_start'])}{end}."
        end = "" if calm["open_ended"] else f" to {fmt(calm['next_end'])}"
        return f"Not calm now. Next calm spell: {fmt(calm['next_start'])}{end}."
    return "Ahora no hay calma, ni un rato de calma en las próximas 48 h." if es else \
        "Not calm now, and no calm spell in the next 48 h."
