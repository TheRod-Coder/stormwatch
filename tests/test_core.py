from datetime import datetime, timedelta, timezone

from stormwatch.assess import assess
from stormwatch.config import Config
from stormwatch.forecast import members_from_hourly, window_probabilities
from stormwatch.geo import distance_km
from stormwatch.lightning import file_start, track
from stormwatch.season import parse_index, phase

CFG = Config()


def test_distance_montevideo_buenos_aires():
    assert 195 < distance_km(-34.90, -56.16, -34.60, -58.38) < 210


def test_parse_index_and_phase():
    text = "  SEAS  YR   TOTAL   ANOM\n  JJA 2026  27.9  1.36\n  JAS 2026  28.1  1.69\n"
    assert parse_index(text) == ("JAS", 2026, 1.69)
    assert phase(1.69) == "strong_el_nino"
    assert phase(0.2) == "neutral"
    assert phase(-0.8) == "la_nina"


def test_file_start():
    k = "GLM-L2-LCFA/2026/353/00/OR_GLM-L2-LCFA_G19_s20263530000000_e2026353000020_c1.nc"
    t = file_start(k)
    assert (t.month, t.day, t.hour) == (12, 19, 0)


def hourly(n_members, storm_members, hours=6, storm_hour=3):
    h = {"time": [(datetime(2026, 12, 19) + timedelta(hours=i)).isoformat() for i in range(hours)]}
    for m in range(n_members):
        sfx = "" if m == 0 else f"_member{m:02d}"
        storm = m < storm_members
        h["cape" + sfx] = [1500 if storm and i == storm_hour else 100 for i in range(hours)]
        h["precipitation" + sfx] = [5 if storm and i == storm_hour else 0 for i in range(hours)]
    return h


def test_window_probability():
    times, members = members_from_hourly(hourly(10, 7))  # storm in hour 3 only
    w = window_probabilities(times, members, CFG)
    assert [round(x["probability"], 2) for x in w] == [0.0, 0.7]


def test_track_approaching_storm():
    # A storm 150 km west of Montevideo that was 190 km west 40 minutes earlier.
    recent = [{"lat": -34.90, "lon": -57.80, "flashes": 20, "nearest_km": 140}]
    earlier = [{"lat": -34.90, "lon": -58.24, "flashes": 15, "nearest_km": 180}]
    s = track(recent, earlier, 40, CFG)[0]
    assert 50 < s["closing_kmh"] < 70
    assert 1.5 < s["eta_hours"] < 2.5


def test_assess_levels():
    season = {"phase": "strong_el_nino", "index": 1.69, "period": "JAS 2026"}
    t0 = datetime(2026, 12, 19, 12)
    forecast = {"runs": 122, "windows": [
        {"start": t0, "end": t0 + timedelta(hours=2), "probability": 0.1},
        {"start": t0 + timedelta(hours=6), "end": t0 + timedelta(hours=8), "probability": 0.45}]}
    r = assess(season, forecast, {"storms": []}, CFG)
    assert r["level"] == "warning"   # 45% passes the El Nino threshold of 40%
    r = assess({"phase": "neutral", "index": 0.1, "period": "x"}, forecast, {"storms": []}, CFG)
    assert r["level"] == "clear"     # but not the normal 60%
    close = {"storms": [{"nearest_km": 10, "direction": 270, "flashes": 9, "eta_hours": None, "speed_kmh": None}]}
    assert assess(None, None, close, CFG)["level"] == "imminent"


def test_alert_rises_and_steps_down_after_an_hour():
    from datetime import timezone
    from stormwatch.alerts import decide
    t = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
    title, st = decide("warning", t, {})
    assert title.startswith("STORM WARNING")
    title, st = decide("warning", t + timedelta(minutes=5), st)
    assert title is None
    title, st = decide("clear", t + timedelta(minutes=10), st)
    assert title is None                      # not yet: waits an hour
    title, st = decide("warning", t + timedelta(minutes=15), st)
    assert title is None                      # flicker back up: no repeat alert
    title, st = decide("clear", t + timedelta(minutes=20), st)
    title, st = decide("clear", t + timedelta(minutes=85), st)
    assert title.startswith("All clear")
    assert st["alerted_level"] == "clear"


def test_push_keys_and_subscriptions():
    from stormwatch.push import parse_subscriptions, private_key, public_key
    k = public_key("some long random text")
    assert k == public_key("some long random text") and len(k) == 87 and k != public_key("other")
    assert private_key("x").private_numbers().private_value > 0
    one = '{"endpoint": "https://web.push.apple.com/a", "keys": {"p256dh": "x", "auth": "y"}}'
    assert len(parse_subscriptions(one)) == 1
    assert len(parse_subscriptions(one + "\n" + one)) == 2
    assert len(parse_subscriptions("[" + one + "," + one + "]")) == 2
    assert parse_subscriptions("  ") == []


def test_send_push_reports_expired_phone(monkeypatch):
    import pytest
    from stormwatch.push import send_push
    monkeypatch.setenv("PUSH_SECRET", "s")
    monkeypatch.setenv("PUSH_SUBSCRIPTIONS", '{"endpoint": "e"}\n{"endpoint": "f"}')
    seen = []

    class Gone(Exception):
        response = type("R", (), {"status_code": 410})()

    def send(sub, payload):
        seen.append(sub["endpoint"])
        if sub["endpoint"] == "f":
            raise Gone()

    with pytest.raises(RuntimeError, match="phone 2 is no longer subscribed"):
        send_push("t", "b", send=send)
    assert seen == ["e", "f"]
    monkeypatch.delenv("PUSH_SUBSCRIPTIONS")
    assert send_push("t", "b") == 0


def test_replay_scoring():
    from datetime import timezone
    from stormwatch.replay import parse_metar_csv, rule_fires, score, windows_from_hourly
    text = "station,valid,wxcodes\nSUMU,2026-12-18 21:43,TS VCSH\nSUMU,2026-12-18 12:00,M\nSUMU,2026-12-19 03:00,RA\n"
    storms, reported = parse_metar_csv(text)
    t = lambda h: datetime(2026, 12, 18, tzinfo=timezone.utc) + timedelta(hours=h)
    assert storms == {t(21)} and len(reported) == 3
    w = windows_from_hourly({"cape": {t(19): 800, t(20): 1200}, "precipitation": {t(19): 1.0, t(20): 1.5},
                             "lifted_index": {t(19): -1, t(20): -4}, "weather_code": {t(20): 95}})
    vals = w[t(18)]
    assert vals["cape"] == 1200 and vals["precipitation"] == 2.5 and vals["lifted_index"] == -4
    assert rule_fires(vals, {"kind": "thunder_code"})
    assert rule_fires(vals, {"kind": "cape_rain", "cape": 1000, "rain": 2})
    assert not rule_fires(vals, {"kind": "li_rain", "li": -6, "rain": 1})
    # warned one window early still counts as a hit; a warning far from any storm is a false alarm
    r = score({t(18), t(27)}, storms, reported | {t(18)})
    assert (r["hits"], r["misses"], r["false_alarms"]) == (1, 0, 1)


def test_comparison_log_keeps_recent_rows(tmp_path):
    from datetime import timezone
    from stormwatch.__main__ import append_log
    p = tmp_path / "log.jsonl"
    p.write_text('{"t": "2026-01-01T00:00+00:00", "level": "clear"}\n')
    status = {"level": "warning", "forecast": None, "smn": {"alerts": [{"area": "x"}]},
              "upstream": {"stations": [{"station": "SAEZ", "thunder_minutes_ago": 10}]},
              "lightning": {"storms": [{"nearest_km": 150.0, "eta_hours": 3.2}]}}
    append_log(p, status, datetime(2026, 12, 19, 21, tzinfo=timezone.utc))
    rows = p.read_text().splitlines()
    assert len(rows) == 1 and '"eta_h": 3.2' in rows[0] and '"SAEZ"' in rows[0] and '"smn_alerts": 1' in rows[0]


def test_combo_rule_uses_whatever_a_model_has():
    from stormwatch.replay import rule_fires
    rule = {"kind": "combo", "cape": 500, "li": 0, "rain": 1}
    assert rule_fires({"cape": None, "lifted_index": None, "precipitation": 0, "weather_code": 95}, rule)
    assert rule_fires({"cape": 600, "lifted_index": None, "precipitation": 1.2, "weather_code": None}, rule)
    assert not rule_fires({"cape": 600, "lifted_index": None, "precipitation": 0.2, "weather_code": 3}, rule)


def test_ingredients_signals_and_assess():
    from datetime import timezone
    from stormwatch.ingredients import signals
    now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
    w = lambda h: now + timedelta(hours=h)
    calm = {"cape": 100, "lifted_index": 3, "precipitation": 0.0, "weather_code": 3}
    stormy = {"cape": 900, "lifted_index": None, "precipitation": 3.0, "weather_code": None}
    mw = {"gfs_seamless": {w(0): calm, w(6): stormy}, "icon_seamless": {w(0): calm, w(6): dict(calm, weather_code=95)}}
    sig = signals(mw, CFG, now)
    assert sig[w(0)] == [] and sig[w(6)] == ["gfs_seamless", "icon_seamless"]
    ing = {"windows": [{"start": w(15), "models": ["gfs_seamless"]}]}
    r = assess(None, None, {"storms": []}, CFG, ingredients=ing)
    assert r["level"] in ("watch", "warning") and any("GFS" in line for line in r["lines"])


UPSTREAM_CSV = """station,valid,lon,lat,wxcodes,alti,gust
SAEZ,2026-12-19 19:00,-58.53,-34.82,M,29.90,M
SAEZ,2026-12-19 21:00,-58.53,-34.82,-TSRA,29.84,40.00
SAEZ,2026-12-19 22:00,-58.53,-34.82,TSRA,29.80,M
SUMU,2026-12-19 19:00,-56.03,-34.84,M,29.95,M
SUMU,2026-12-19 22:00,-56.03,-34.84,M,29.85,M
"""


def test_upstream_summary():
    from datetime import timezone
    from stormwatch.upstream import parse_rows, summarise
    now = datetime(2026, 12, 19, 22, 20, tzinfo=timezone.utc)
    st = {s["station"]: s for s in summarise(parse_rows(UPSTREAM_CSV), CFG, now)}
    assert st["SAEZ"]["thunder_minutes_ago"] == 20 and st["SAEZ"]["direction"] == "west"
    assert st["SAEZ"]["max_gust_kt"] == 40
    assert st["SUMU"]["pressure_3h"] == round((29.85 - 29.95) * 33.8639, 1)
    assert st["SUMU"]["pressure_1h"] is None      # no report 1 h earlier


def test_replay_onsets():
    from stormwatch.replay import onsets
    t = lambda h: datetime(2026, 1, 1) + timedelta(hours=h)
    assert onsets({t(0), t(1), t(2), t(10), t(11)}) == [t(0), t(10)]


def test_assess_upstream():
    up = {"stations": [
        {"station": "SAEZ", "name": "Ezeiza", "distance_km": 230, "direction": "west", "thunder_minutes_ago": 20,
         "pressure_1h": -0.3, "pressure_3h": -1.0, "max_gust_kt": 40},
        {"station": "SUMU", "name": "Carrasco", "distance_km": 15, "direction": "northeast", "thunder_minutes_ago": None,
         "pressure_1h": -2.4, "pressure_3h": -3.4, "max_gust_kt": None}]}
    r = assess(None, None, {"storms": []}, CFG, upstream=up)
    assert r["level"] == "watch"
    text = " ".join(r["lines"])
    assert "Ezeiza (230 km west)" in text and "51%" in text and "falling fast" in text and "74 km/h" in text
    up["stations"][0]["station"] = "SBPK"                      # Pelotas: rarely reaches Montevideo
    up["stations"][1]["pressure_1h"] = up["stations"][1]["pressure_3h"] = 0
    r = assess(None, None, {"storms": []}, CFG, upstream=up)
    assert r["level"] == "clear" and "rarely" in " ".join(r["lines"])


def test_satellite_geometry_and_growth():
    import numpy as np
    from stormwatch.satellite import growing_storms, scan_to_latlon
    proj = {"semi_major_axis": 6378137.0, "semi_minor_axis": 6356752.31414,
            "perspective_point_height": 35786023.0, "longitude_of_projection_origin": -75.2}
    lat, lon = scan_to_latlon(np.array([[0.0]]), np.array([[0.0]]), proj)
    assert abs(lat[0, 0]) < 1e-6 and abs(lon[0, 0] + 75.2) < 1e-6
    off = scan_to_latlon(np.array([[0.2]]), np.array([[0.2]]), proj)[0]
    assert np.isnan(off[0, 0])                                   # off the Earth's disk
    la, lo = np.meshgrid(np.linspace(-35.5, -34.5, 20), np.linspace(-57.0, -56.0, 20), indexing="ij")
    before = np.full(la.shape, 265.0)                            # cumulus 30 min ago
    now = before.copy()
    now[:6, :6] = 230.0                                          # a corner grew tall and cold
    found = growing_storms(now, before, la, lo, CFG)
    assert len(found) == 1 and found[0]["coldest_c"] == -43
    clear = np.full(la.shape, 290.0)                             # anvil over clear sky: ignored
    assert growing_storms(now, clear, la, lo, CFG) == []


CAP_DOC = """<?xml version="1.0"?><alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><info>
<event>Tormentas</event><severity>Moderate</severity><expires>2026-12-20T06:00:00-03:00</expires>
<area><areaDesc>Gualeguaychú</areaDesc><polygon>-33.0,-58.6 -33.2,-58.4 -33.1,-58.2 -33.0,-58.6</polygon></area>
<area><areaDesc>Bariloche</areaDesc><polygon>-41.1,-71.3 -41.2,-71.2 -41.1,-71.1 -41.1,-71.3</polygon></area>
</info><info><event>Calor extremo</event><severity>Severe</severity>
<area><areaDesc>Buenos Aires</areaDesc><polygon>-34.6,-58.4 -34.7,-58.3 -34.6,-58.2 -34.6,-58.4</polygon></area></info></alert>"""


def test_smn_cap_parsing():
    from stormwatch.smn import cap_links, parse_cap
    from datetime import timezone
    alerts = parse_cap(CAP_DOC, CFG, now=datetime(2026, 12, 19, 23, tzinfo=timezone.utc))
    assert parse_cap(CAP_DOC, CFG, now=datetime(2026, 12, 21, tzinfo=timezone.utc)) == []   # expired
    assert [(a["area"], a["level"], a["phenomenon"]) for a in alerts] == [("Gualeguaychú", "yellow", "Tormentas")]
    rss = '<rss><item><link>https://ssl.smn.gob.ar/CAP/CAP_20261219_1.xml</link></item></rss>'
    assert cap_links(rss) == ["https://ssl.smn.gob.ar/CAP/CAP_20261219_1.xml"]
    r = assess(None, None, {"storms": []}, CFG, smn={"alerts": alerts})
    assert r["level"] == "watch" and "Gualeguaychú" in " ".join(r["lines"])


def test_errors_never_carry_urls():
    import requests
    from stormwatch.__main__ import short_error
    resp = requests.Response()
    resp.status_code = 429
    e = requests.HTTPError("429 for url: https://x.test/?latitude=-34.91&longitude=-56.17", response=resp)
    assert short_error(e) == "HTTP 429 (rate limited)"
    assert "latitude" not in short_error(RuntimeError("failed https://x.test/?latitude=-34.91"))


def _hours(now, n=48, over=None):
    from datetime import timedelta
    base = {"rain_mm": 0.0, "rain_prob": 5, "gust_kmh": 20, "wind_kmh": 10, "wind_dir": 90, "code": 1, "temp": 24}
    out = []
    for i in range(n):
        h = dict(base, t=now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=i))
        h.update((over or {}).get(i, {}))
        out.append(h)
    return out


def test_calm_spells():
    from datetime import timedelta, timezone
    from stormwatch.weather import calm_spells, storm_hours
    now = datetime(2026, 12, 20, 12, 10, tzinfo=timezone.utc)
    hours = _hours(now, 12, over={3: {"rain_mm": 2.0}, 4: {"gust_kmh": 55}})
    c = calm_spells(hours, [], CFG, now)
    assert c["now"] and c["until"] == hours[3]["t"]
    # storm windows from other layers count as not calm
    spans = storm_hours(None, {"windows": [{"start": hours[0]["t"], "models": ["gfs_seamless"]}]}, None, 0.4, now)
    c = calm_spells(hours, spans, CFG, now)
    assert not c["now"] and c["next_start"] == hours[5]["t"] and c["open_ended"]
    assert calm_spells(_hours(now, 6), [], CFG, now)["open_ended"]


def test_wind_and_heavy_rain_raise_watch():
    from datetime import timezone
    from stormwatch.weather import calm_spells
    now = datetime.now(timezone.utc)
    quiet = _hours(now)
    w = {"hours": quiet, "calm": calm_spells(quiet, [], CFG, now)}
    r = assess(None, None, {"storms": []}, CFG, weather=w)
    assert r["level"] == "clear" and any(l.startswith("Calm") for l in r["lines"])
    windy = _hours(now, over={2: {"gust_kmh": 72}})
    r = assess(None, None, {"storms": []}, CFG, weather={"hours": windy})
    assert r["level"] == "watch" and "72 km/h" in " ".join(r["lines"])
    wet = _hours(now, over={5: {"rain_mm": 9}, 6: {"rain_mm": 8}, 7: {"rain_mm": 6}})
    r = assess(None, None, {"storms": []}, CFG, weather={"hours": wet})
    assert r["level"] == "watch" and "Heavy rain: about 23 mm" in " ".join(r["lines"])


def test_pressure_history_for_home():
    from datetime import timedelta, timezone
    from stormwatch.upstream import summarise
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    rows = [{"station": "SUMU", "t": now - timedelta(hours=h), "lat": -34.84, "lon": -56.03, "wx": "",
             "hpa": 1012 - h * 0.2, "gust_kt": None, "wind_kt": 8, "wind_dir": 120} for h in range(30, -1, -1)]
    home = summarise(rows, CFG, now)[0]
    assert len(home["pressure_history"]) == 25 and home["wind_kt"] == 8


def test_strike_summary():
    import numpy as np
    from stormwatch.lightning import strike_summary
    lat = np.array([-34.0, -34.85, -33.0]); lon = np.array([-57.0, -56.2, -58.0]); age = np.array([25.0, 3.2, 1.0])
    out = strike_summary(lat, lon, age, CFG)
    assert out["strike_count"] == 3 and out["strikes"][0][2] == 1.0          # newest first
    assert out["nearest_strike"]["minutes_ago"] == 3 and out["nearest_strike"]["km"] < 10
    assert strike_summary(np.empty(0), np.empty(0), np.empty(0), CFG)["nearest_strike"] is None


def test_send_push_to_signed_up_phones(monkeypatch):
    from stormwatch.push import list_token, send_push
    monkeypatch.setenv("PUSH_SECRET", "s")
    monkeypatch.setenv("PUSH_SUBSCRIPTIONS", '{"endpoint": "mine"}')
    dropped, seen = [], []

    class Gone(Exception):
        response = type("R", (), {"status_code": 410})()

    def send(sub, payload):
        seen.append(sub["endpoint"])
        if sub["endpoint"] == "old":
            raise Gone()

    signups = lambda secret: [{"endpoint": "mine"}, {"endpoint": "friend"}, {"endpoint": "old"}]
    n = send_push("t", "b", send=send, fetch_signups=signups, drop=lambda s, e: dropped.append(e))
    assert n == 2 and seen == ["mine", "friend", "old"] and dropped == ["old"]   # no duplicate, gone one dropped
    assert list_token("s") == list_token("s") != list_token("t")


def test_assess_in_spanish_keeps_level():
    season = {"phase": "strong_el_nino", "index": 1.8, "period": "OND"}
    close = {"storms": [{"nearest_km": 150.0, "direction": 250, "flashes": 40, "eta_hours": 3.5,
                         "closing_kmh": 45, "speed_kmh": 40}],
             "growth": {"km": [60, 150], "now": [0, 40], "before": [0, 12]}}
    en = assess(season, None, close, CFG)
    es = assess(season, None, close, CFG, lang="es")
    assert en["level"] == es["level"] == "warning"
    assert len(en["lines"]) == len(es["lines"])
    assert es["lines"][0].startswith("Temporada: El Niño fuerte")
    assert "Tormenta a 150 km al oeste" in es["lines"][2] and "3,5 h" in es["lines"][2]


def test_push_carries_both_languages(monkeypatch):
    import json as _json
    from stormwatch.push import send_push
    sent = []
    monkeypatch.setenv("PUSH_SECRET", "x")
    monkeypatch.setenv("PUSH_SUBSCRIPTIONS", '[{"endpoint": "https://web.push.apple.com/a", "keys": {}}]')
    n = send_push("Storm", "line", send=lambda sub, payload: sent.append(_json.loads(payload)),
                  fetch_signups=lambda s: [], spanish=("Tormenta", "línea " * 500))
    assert n == 1 and sent[0]["title_es"] == "Tormenta" and len(sent[0]["body_es"]) <= 1300
def test_meteofrance_counts_only_for_the_day_ahead():
    from datetime import datetime, timedelta, timezone
    from stormwatch.ingredients import signals
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    stormy = {"weather_code": 95, "cape": 2000, "lifted_index": -3, "rain": 10, "precipitation": 10}
    near, far = now + timedelta(hours=3), now + timedelta(hours=24)
    sig = signals({"meteofrance_arpege_world": {near: stormy, far: stormy}}, CFG, now)
    assert sig[near] == [] and sig[far] == ["meteofrance_arpege_world"]


def test_predictor_features_and_live_chances():
    from datetime import datetime, timedelta, timezone
    from stormwatch import predictor as P
    now = datetime(2026, 12, 20, 3, tzinfo=timezone.utc)
    stormy = {"cape": 2000.0, "lifted_index": -4.0, "precipitation": 8.0, "weather_code": 95}
    raw = {m: {P.window_of(now + timedelta(hours=h)): stormy for h in range(0, 48, 3)}
           for m in P.MODELS + P.DAY1_MODELS}
    f = P.features("next12", now, raw, {"SAEZ": {now - timedelta(minutes=30)}}, -4.0)
    assert f["ecmwf_ifs025_thunder"] == 1 and f["thunder_near_upstream"] == 0.5 and f["pressure_fall"] > 1
    assert "thunder_home" not in P.features("tomorrow", now, raw)
    names = list(f) + ["lightning_near", "lightning_mid"]
    model = {"trained": "t", "horizons": {
        "next12": {"names": names, "mean": [0] * len(names), "std": [1] * len(names),
                   "weights": [0.1] * len(names), "bias": -3, "alert_cut": 0.3},
        "tomorrow": {"names": ["gfs_seamless_thunder"], "mean": [0], "std": [1], "weights": [2], "bias": -1,
                     "alert_cut": 0.3}}}
    up = {"stations": [{"station": "SUMU", "thunder_minutes_ago": None, "pressure_3h": -1.0}]}
    no_light = P.live_chances({"raw": raw}, up, now, model=model)
    assert "next12" not in no_light and no_light["tomorrow"]["chance"] > 0.7
    recent = {"rings": [0.5, 0, 0, 0.5], "mean_km": 150.0}
    both = P.live_chances({"raw": raw}, up, now, model=model,
                          lightning={"glm_recent": recent, "glm_earlier": {"rings": [0, 0, 0, 1], "mean_km": 300.0}})
    assert 0 < both["next12"]["chance"] < 1


def test_fill_from_previous(tmp_path):
    import json as _json
    from datetime import datetime, timedelta, timezone
    from stormwatch.__main__ import fill_from_previous
    now = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
    hours = [{"t": (now + timedelta(hours=h)).isoformat(), "rain_mm": 0} for h in (-3, 0, 2)]
    prev = {"generated_at": (now - timedelta(hours=1)).isoformat(), "weather": {"now": {"temp": 20}, "hours": hours},
            "lightning": {"strikes": [1]}}
    path = tmp_path / "prev.json"
    path.write_text(_json.dumps(prev))
    status = {"weather": None, "lightning": None}
    fill_from_previous(status, path, now)
    assert status["weather"]["from"] == prev["generated_at"] and len(status["weather"]["hours"]) == 2
    assert status["lightning"] is None                       # never filled in
    old = {**prev, "generated_at": (now - timedelta(hours=5)).isoformat()}
    path.write_text(_json.dumps(old))
    status = {"weather": None}
    fill_from_previous(status, path, now)
    assert status["weather"] is None                          # too old to stand in


def test_retrain_guard():
    from stormwatch.retrain_guard import worse
    old = {"next12": {"predictor": {"brier_skill": 0.40}}, "tomorrow": {"predictor": {"brier_skill": 0.30}}}
    new = {"next12": {"predictor": {"brier_skill": 0.39}}, "tomorrow": {"predictor": {"brier_skill": 0.20}}}
    assert worse(old, new) == ["tomorrow"] and worse({}, new) == []


def test_observed_now_beats_model():
    from datetime import timezone
    from stormwatch.upstream import sky_code
    from stormwatch.weather import use_observed
    assert sky_code("", ["SCT", "BKN"]) == 2 and sky_code("-RA", ["FEW"]) == 61
    assert sky_code("+SHRA", []) == 82 and sky_code("VCTS", []) == 95 and sky_code("", []) == 0
    now = datetime(2026, 12, 20, 15, 10, tzinfo=timezone.utc)
    model = {"temp": 21.7, "feels_like": 26.1, "code": 81, "rain_mm": 1.08}
    sumu = {"sky_code": 2, "temp_c": 26.0, "last_report": "2026-12-20T15:00:00+00:00"}
    got = use_observed(model, sumu, now)
    assert got["code"] == 2 and got["temp"] == 26.0 and got["rain_mm"] == 0.0 and got["model_code"] == 81
    assert got["feels_like"] == 30.4
    old = dict(sumu, last_report="2026-12-20T12:00:00+00:00")
    assert use_observed(model, old, now) == model


def test_metoffice_raises_watch_and_reads_both_languages():
    from datetime import timezone
    from stormwatch.assess import assess
    from stormwatch.metoffice import score
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    w = lambda h, p: {"start": (now + timedelta(hours=h)).isoformat(), "end": (now + timedelta(hours=h + 3)).isoformat(),
                      "chance": p, "near": p}
    quiet = {"run": now.isoformat(), "windows": [w(0, 0.05), w(3, 0.1)]}
    stormy = {"run": now.isoformat(), "windows": [w(0, 0.05), w(15, 0.45)]}
    assert assess(None, None, None, CFG, metoffice=quiet)["level"] == "clear"
    r = assess(None, None, None, CFG, metoffice=stormy)
    assert r["level"] == "watch" and any("Met Office: 45%" in x for x in r["lines"])
    soon = {"run": now.isoformat(), "windows": [w(2, 0.5)]}
    assert assess(None, None, None, CFG, metoffice=soon)["level"] == "warning"
    es = assess(None, None, None, CFG, metoffice=stormy, lang="es")["lines"]
    assert any("probabilidad de rayos" in x for x in es)
    run = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = [{"run": run.isoformat(), "end": (run + timedelta(hours=h)).isoformat(), "chance": p}
            for h, p in ((3, 0.6), (6, 0.0), (9, 0.0))]
    got = score(rows, [run + timedelta(hours=2)])[0]
    assert got["thunder"] == 1 and got["cuts"][0.3] == (1, 0) and got["brier_skill"] > 0.5


def test_tracker_arrival_alone_no_longer_alerts_and_growth_does():
    storm = {"nearest_km": 70.0, "direction": 250, "flashes": 40, "eta_hours": 0.5, "closing_kmh": 80, "speed_kmh": 80}
    quiet = {"storms": [storm], "growth": {"km": [60, 150], "now": [0, 30], "before": [0, 45]}}
    assert assess(None, None, quiet, CFG)["level"] == "clear"        # shrinking lightning, jumpy centre
    near = {"storms": [storm], "growth": {"km": [60, 150], "now": [3, 30], "before": [1, 45]}}
    r = assess(None, None, near, CFG)
    assert r["level"] == "imminent" and any("growing" in x for x in r["lines"])


def test_own_predictor_tempers_model_only_warnings():
    from datetime import timezone
    now = datetime.now(timezone.utc)
    ingredients = {"windows": [{"start": now + timedelta(hours=3), "models": ["gfs_seamless"]}]}
    low = {"next12": {"chance": 0.1, "alert_at": 0.26}}
    high = {"next12": {"chance": 0.4, "alert_at": 0.26}}
    assert assess(None, None, None, CFG, ingredients=ingredients)["level"] == "warning"
    assert assess(None, None, None, CFG, ingredients=ingredients, predictor=high)["level"] == "warning"
    r = assess(None, None, None, CFG, ingredients=ingredients, predictor=low)
    assert r["level"] == "watch" and any("own forecast is 10%" in x for x in r["lines"])
    near = {"storms": [], "growth": {"km": [60, 150], "now": [5, 30], "before": [1, 10]}}
    assert assess(None, None, near, CFG, predictor=low)["level"] == "imminent"   # real lightning is never tempered


def test_own_predictor_warns_by_itself():
    from datetime import timezone
    from stormwatch.weather import calm_spells, storm_hours
    say = lambda p: {"next12": {"chance": p, "alert_at": CFG.own_warning_chance}}
    r = assess(None, None, None, CFG, predictor=say(0.15))           # no model, no lightning: still a warning
    assert r["level"] == "warning" and r["lines"][0].startswith("Stormwatch's own forecast: 15% chance")
    assert "15% de probabilidad" in assess(None, None, None, CFG, predictor=say(0.15), lang="es")["lines"][0]
    assert assess(None, None, None, CFG, predictor=say(0.149))["level"] == "clear"
    assert assess(None, None, None, CFG, predictor={"next12": {"chance": None, "alert_at": 0.15}})["level"] == "clear"
    assert assess(None, None, None, CFG, predictor=None)["level"] == "clear"
    # tomorrow's chance does not warn, however high
    assert assess(None, None, None, CFG, predictor={"tomorrow": {"chance": 0.9, "alert_at": 0.4}})["level"] == "clear"
    # and the same message never promises calm for those hours
    now = datetime(2026, 12, 21, 18, tzinfo=timezone.utc)
    hours = [{"t": now + timedelta(hours=h), "rain_mm": 0, "rain_prob": 0, "gust_kmh": 10, "code": 0} for h in range(48)]
    calm = calm_spells(hours, storm_hours(None, None, None, 0.4, now, predictor=say(0.4)), CFG, now)
    assert not calm["now"] and calm["next_start"] == now + timedelta(hours=12)
    assert calm_spells(hours, storm_hours(None, None, None, 0.4, now, predictor=say(0.1)), CFG, now)["now"]


def test_next12_uses_the_configured_warning_level():
    from datetime import timezone
    from stormwatch import predictor as P
    m = {"names": ["season_sin"], "mean": [0], "std": [1], "weights": [0], "bias": 0, "alert_cut": 0.42}
    model = {"trained": "t", "horizons": {"next12": m, "tomorrow": m}}
    out = P.live_chances({"raw": {}}, None, datetime(2026, 12, 21, 18, tzinfo=timezone.utc), model=model)
    assert out["next12"]["alert_at"] == CFG.own_warning_chance and out["tomorrow"]["alert_at"] == 0.42


def test_growth_counts_rings():
    from stormwatch.lightning import growth
    r = growth([CFG.lat + 0.1, CFG.lat + 1.0], [CFG.lon, CFG.lon], [CFG.lat + 1.0], [CFG.lon], CFG)
    assert r["now"] == [1, 2] and r["before"] == [0, 1]


def test_area_prev_features_and_live_needs_them():
    from datetime import timezone
    from stormwatch import predictor as P
    from stormwatch.ingredients import to_json
    from stormwatch.replay import merge_windows
    now = datetime(2026, 12, 20, 3, tzinfo=timezone.utc)
    stormy = {"cape": 2000.0, "lifted_index": -4.0, "precipitation": 8.0, "weather_code": 95}
    calm = {"cape": 0.0, "lifted_index": 3.0, "precipitation": 0.0, "weather_code": 1}
    ws = lambda w: {P.window_of(now + timedelta(hours=h)): w for h in range(0, 48, 3)}
    raw = {m: ws(calm) for m in P.MODELS + P.DAY1_MODELS}
    merged = merge_windows([ws(calm), ws(stormy)])
    assert next(iter(merged.values()))["cape"] == 2000 and next(iter(merged.values()))["lifted_index"] == -4
    area = {m: merged for m in P.MODELS + P.DAY1_MODELS}
    prev = {m: ws(stormy) for m in P.MODELS}
    f = P.features("next12", now, raw, area=area, prev=prev)
    assert f["gfs_seamless_area_thunder"] == 1 and f["gfs_seamless_thunder"] == 0
    assert f["icon_seamless_prev_thunder"] == 1 and f["icon_seamless_steady"] == 0
    names = ["gfs_seamless_area_rain", "gfs_seamless_prev_rain"]
    model = {"trained": "t", "horizons": {"tomorrow": {"names": names, "mean": [0, 0], "std": [1, 1],
                                                       "weights": [1, 1], "bias": -2, "alert_cut": 0.3}}}
    assert "tomorrow" not in P.live_chances({"raw": raw}, {}, now, model=model)      # inputs missing: no answer
    extras = {"at": now.isoformat(), "area": to_json(area), "prev": to_json(prev)}
    assert "tomorrow" in P.live_chances({"raw": raw, "extras": extras}, {}, now, model=model)


def test_calibration_nostorm_weights_and_training_runs():
    import random
    from datetime import timezone
    import numpy as np
    from stormwatch import predictor as P
    a, b = P.platt(np.array([0.6] * 100), np.array([1.0] * 20 + [0.0] * 80))
    q = 1 / (1 + np.exp(-(a * np.log(0.6 / 0.4) + b)))
    assert abs(q - 0.2) < 0.05                                 # says 60% but storms come 20%: scaled down
    t0 = datetime(2026, 12, 19, 21, tzinfo=timezone.utc)
    rows = [{"horizon": "next12", "t0": t0.isoformat(), "storm": 0}, {"horizon": "next12", "t0": t0.isoformat(), "storm": 1}]
    w = P.weigh_nostorm(rows, [{"t": t0 + timedelta(hours=3), "level": "warning"}])
    assert w[0]["weight"] == P.NOSTORM_WEIGHT and "weight" not in w[1]
    random.seed(1)
    start = P.TEST_FROM - timedelta(days=900)
    rows = []
    for i in range(3000):
        x = random.random()
        rows.append({"horizon": "next12", "t0": (start + timedelta(hours=9 * i)).isoformat(),
                     "storm": int(random.random() < x * 0.4), "rules": int(x > 0.6), "signal": x,
                     "src_signal": int(x > 0.6)})
    model, report = P.train_and_test(rows, learners=("logistic",))      # CI has no scikit-learn
    r = report["next12"]
    assert r["predictor"]["brier_skill"] > 0 and r["reliability"] and "signal" in r["sources"]
    assert "src_signal" not in model["horizons"]["next12"]["names"]
    assert "Scoreboard" in P.report_md(report, P.nostorm_summary([]))


def test_calm_spells_with_local_ensemble_times():
    from datetime import timezone
    from stormwatch.weather import calm_spells, storm_hours
    now = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
    forecast = {"windows": [{"start": datetime(2026, 12, 22, 15), "end": datetime(2026, 12, 22, 17), "probability": 0.5}]}
    spans = storm_hours(forecast, None, None, 0.4, now)
    assert spans[0][0] == datetime(2026, 12, 22, 18, tzinfo=timezone.utc)      # 15:00 Montevideo
    hours = [{"t": now + timedelta(hours=h), "rain_mm": 0, "rain_prob": 0, "gust_kmh": 5, "code": 0} for h in range(8)]
    c = calm_spells(hours, spans, CFG, now)
    assert c["now"] and c["until"] == datetime(2026, 12, 22, 18, tzinfo=timezone.utc)


def test_safe_assess_leaves_out_a_broken_source():
    from stormwatch.__main__ import safe_assess
    errors = []
    sources = dict(season=None, forecast=None, lightning=None, ingredients=None, upstream=None, satellite=None,
                   smn=None, weather=None, metoffice={"windows": [{"start": "not a time", "chance": 0.9}]}, predictor=None)
    en, es = safe_assess(sources, CFG, errors)
    assert en["level"] == "clear" and errors and errors[0].startswith("metoffice: left out")


def _care_service(monkeypatch, families, fail_claim=False):
    import requests
    monkeypatch.setenv("PUSH_SECRET", "s")
    monkeypatch.setenv("SIGNUP_URL", "https://signup.test")
    calls = []

    class Reply:
        def __init__(self, code, body=None):
            self.status_code, self.body = code, body

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError("https://signup.test/care/private-id")

        def json(self):
            return self.body

    class Http:
        def get(self, url, **kw):
            return Reply(404) if families is None else Reply(200, families)

        def post(self, url, json, **kw):
            action = url.rsplit("/", 1)[1]
            calls.append((action, json))
            return Reply(500 if fail_claim and action == "claim" else 200)
    return Http(), calls


CARE = [{"id": "f", "due": [{"r": "r1", "x": "scrambled"}], "phones": [{"endpoint": "a"}, {"endpoint": "b"}]}]


def test_care_reminders_sent_once_and_gone_phones_dropped(monkeypatch):
    import json as _json
    from stormwatch.care import send_care_reminders
    http, calls = _care_service(monkeypatch, CARE)
    sent = []

    def send(sub, payload):
        assert calls[0][0] == "claim"           # marked before anything goes out
        if sub["endpoint"] == "a":
            e = Exception("gone")
            e.response = type("R", (), {"status_code": 410})()
            raise e
        sent.append(_json.loads(payload))
    assert send_care_reminders(send=send, session=http) == 1
    assert sent[0]["care"] == "scrambled" and sent[0]["title_es"]
    assert [c[0] for c in calls] == ["claim", "gone"] and calls[1][1]["endpoint"] == "a"


def test_care_reminders_retry_when_nobody_was_reached(monkeypatch):
    import pytest
    from stormwatch.care import send_care_reminders
    http, calls = _care_service(monkeypatch, CARE)

    def send(sub, payload):
        raise OSError("private endpoint")
    with pytest.raises(RuntimeError) as e:
        send_care_reminders(send=send, session=http)
    assert "private" not in str(e.value)
    assert [c[0] for c in calls] == ["claim", "release"]

    http, calls = _care_service(monkeypatch, CARE, fail_claim=True)
    with pytest.raises(RuntimeError):
        send_care_reminders(send=lambda *a: pytest.fail("must not send unmarked"), session=http)


def test_care_waits_for_the_service(monkeypatch):
    from stormwatch.care import send_care_reminders
    http, _ = _care_service(monkeypatch, None)
    assert send_care_reminders(session=http) == 0
    monkeypatch.delenv("SIGNUP_URL")
    assert send_care_reminders(session=http) == 0


def test_warning_alerts_again_after_a_half_hour_lull():
    from stormwatch.alerts import decide
    t = datetime(2026, 12, 22, 20, 10, tzinfo=timezone.utc)
    st = {"alerted_level": "warning", "last_alert": {"at": (t - timedelta(hours=1)).isoformat()}}
    for m in range(0, 55, 5):
        title, st = decide("watch", t + timedelta(minutes=m), st)
    assert st["alerted_level"] == "watch"
    title, st = decide("warning", t + timedelta(minutes=51), st)
    assert title and title.startswith("STORM WARNING")


def test_long_warning_is_repeated_every_six_hours():
    from stormwatch.alerts import decide, spanish_title
    t = datetime(2026, 12, 22, 3, 25, tzinfo=timezone.utc)
    st = {"alerted_level": "warning", "last_alert": {"at": t.isoformat()}}
    title, st = decide("warning", t + timedelta(hours=5), st)
    assert title is None
    title, st = decide("warning", t + timedelta(hours=6), st)
    assert title.startswith("Still on: STORM WARNING")
    assert spanish_title(title).startswith("Sigue vigente: AVISO")


def test_tomorrow_io_parse_reuse_and_no_key():
    from stormwatch.tomorrowio import fetch_tomorrow, max_within, parse, score_log
    payload = {"data": {"timelines": [{"intervals": [
        {"startTime": "2026-12-22T21:00:00Z", "values": {"thunderstormProbability": 20, "weatherCode": 1001}},
        {"startTime": "2026-12-22T22:00:00Z", "values": {"thunderstormProbability": 65, "weatherCode": 8000}}]}]}}
    hours = parse(payload)
    assert hours[1]["thunder"] == 0.65 and hours[1]["storm_code"]
    now = datetime(2026, 12, 22, 21, 10, tzinfo=timezone.utc)
    assert fetch_tomorrow(Config(), now=now, key="") is None
    prev = {"fetched": (now - timedelta(minutes=10)).isoformat(), "hours": hours}
    assert fetch_tomorrow(Config(), now=now, previous=prev, key="x")["hours"] == hours   # no new call
    assert max_within(prev, now) == 0.65
    rows = [{"t": "2026-12-22T21:00+00:00", "tomorrow_max_12h": 0.65}, {"t": "2026-12-23T12:00+00:00", "tomorrow_max_12h": 0.1}]
    sc = score_log(rows, [datetime(2026, 12, 22, 23, 0, tzinfo=timezone.utc)])
    assert sc["steps"] == 2 and sc["brier_skill"] > 0


def test_smn_wrf_run_choice_features_and_reuse():
    from stormwatch import smn_wrf as W
    at = lambda h, m=0, d=22: datetime(2026, 12, d, h, m, tzinfo=timezone.utc)
    assert W.run_for(at(14, 55)) == at(0) and W.run_for(at(15)) == at(12) and W.run_for(at(2)) == at(12, d=21)
    hour = lambda mm: [mm, mm / 10, 0.0] * 3
    hours = {h: hour(0.0) for h in W.LIVE_LEADS}
    hours[10] = hour(20.0)
    f = W.rain_features(hours, at(12), at(15))              # forecast hours 4 to 15
    assert f["smnwrf_max50"] > 0.7 and f["smnwrf_soon"] == 0      # the rain comes after the first six hours
    assert W.rain_features(hours, at(12), at(23))["smnwrf_max50"] == 0       # already past
    assert W.rain_features({4: hour(1.0)}, at(12), at(15)) is None           # too few hours to be fair
    calls = []
    def read(items):
        calls.append(items[0][0])
        return [hour(1.0) if items[0][0] == at(12) else None for _ in items]
    block = W.fetch_smn_wrf(Config(), now=at(16), read=read)
    assert W.fetch_smn_wrf(Config(), now=at(20), previous=block, read=read) is block and len(calls) == 1
    late = W.fetch_smn_wrf(Config(), now=at(3, 10, d=23), previous=block, read=read)      # next run not there yet
    assert late is block and W.live_features(late, at(3, 10, d=23)) and W.live_features(late, at(12, d=23)) is None


def test_airmass_features_missing_and_stormy():
    from stormwatch.airmass import air_features
    cloudy = air_features({"clear_near": 0.0, "clear_up": 0.3})
    assert cloudy["air_cape_near"] == 0 and cloudy["air_clear_up"] == 0.3
    calm = air_features({"clear_near": 1.0, "CAPE_near": 0.0, "LI_near": 8.0, "TPW_near": 15.0})
    stormy = air_features({"clear_near": 1.0, "CAPE_near": 1500.0, "LI_near": -5.0, "TPW_near": 45.0})
    assert all(0 < calm[k] < stormy[k] for k in ("air_cape_near", "air_li_near", "air_tpw_near"))


def test_predictor_falls_back_to_basic_model_without_the_added_sources():
    from stormwatch import predictor as P
    now = datetime(2026, 12, 20, 3, tzinfo=timezone.utc)
    raw = {m: {} for m in P.MODELS + P.DAY1_MODELS}
    m = lambda names, bias: {"names": names, "mean": [0] * len(names), "std": [1] * len(names),
                             "weights": [1] * len(names), "bias": bias, "alert_cut": 0.3}
    model = {"trained": "t", "horizons": {"tomorrow": m(["season_sin", "air_cape_up"], 2)},
             "basic": {"tomorrow": m(["season_sin"], -2)}}
    air = {"clear_up": 0.9, "CAPE_up": 900.0}
    full = P.live_chances({"raw": raw}, {}, now, model=model, air=air)["tomorrow"]
    basic = P.live_chances({"raw": raw}, {}, now, model=model)["tomorrow"]
    assert full["chance"] > 0.8 and "basic" not in full and basic["chance"] < 0.2 and basic["basic"]
    assert "tomorrow" not in P.live_chances({"raw": raw}, {}, now, model={**model, "basic": {}})


def test_added_histories_join_and_train_both_models():
    import random
    from stormwatch import predictor as P
    random.seed(2)
    start = (P.TEST_FROM - timedelta(days=900)).replace(hour=3)
    rows, air, runs = [], {}, {}
    for i in range(1200):
        t = start + timedelta(hours=24 * i)
        x = random.random()
        rows.append({"horizon": "next12", "t0": t.isoformat(), "storm": int(random.random() < x * 0.5), "rules": 0,
                     "signal": random.random()})
        air[t.strftime("%Y-%m-%dT%H:%M")] = {"clear_near": 1.0, "CAPE_near": x * 2000}
        if i % 50:                                                   # some runs are missing from the archive
            runs[(t - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")] = {str(h): [x * 20, x, 0.0] * 3 for h in range(4, 25)}
    joined = P.add_smn_wrf(P.add_airmass(rows, air), runs)
    assert "smnwrf_max50" in joined[1] and "smnwrf_max50" not in joined[0] and "air_cape_near" in joined[0]
    model, report = P.train_and_test(joined, learners=("logistic",))
    assert "smnwrf_max50" in model["horizons"]["next12"]["names"]
    assert model["basic"]["next12"]["names"] == ["rules", "signal"]
    r = report["next12"]
    assert r["predictor"]["brier_skill"] > r["without_added"]["predictor"]["brier_skill"]
    assert "Without satellite air" in P.report_md(report)


def test_inumet_parse_window_and_outage():
    import requests as rq
    from stormwatch import inumet as I
    payload = {"estaciones": [{"displayName": "Colonia"}, {"displayName": "Elsewhere"}],
               "fechas": [f"2026-12-22T{h}:00:00.000-03:00" for h in (16, 17, 18, 19)],
               "observaciones": [{"iFechas": [0, 1, 2, 3], "datos": [[9.0, 1.0, None, 2.5], [5, 5, 5, 5]]}]}
    series = I.parse(payload)
    assert list(series) == ["Colonia"] and series["Colonia"]["2026-12-22T22:00"] == 2.5       # 19:00 here is 22:00 UTC
    at = lambda h, m=0: datetime(2026, 12, 22, h, m, tzinfo=timezone.utc)
    assert I.recent_rain(series, at(22))["Colonia"] == 3.5 and I.recent_rain(series, at(10)) is None

    class Site:
        calls, up = 0, True
        def get(self, *a, **k):
            self.calls += 1
            if not self.up:
                raise rq.ConnectionError("down")
            class R:
                raise_for_status = staticmethod(lambda: None)
                json = staticmethod(lambda: payload)
            return R
    site = Site()
    block = I.fetch_inumet(now=at(22, 40), session=site)
    assert block["rain_3h_mm"]["Colonia"] == 3.5 and I.rain_inputs(block["rain_3h_mm"])["inumet_rain_colonia"] > 0.4
    assert I.fetch_inumet(now=at(22, 50), session=site, previous=block) is block and site.calls == 1
    site.up = False
    assert I.fetch_inumet(now=at(23, 30), session=site, previous=block) is block           # site down: still recent enough
    try:
        I.fetch_inumet(now=at(22) + timedelta(hours=4), session=site, previous=block)
        assert False, "old readings must not be reused"
    except rq.ConnectionError:
        pass


def test_push_carries_a_fallback_the_iphone_shows_by_itself(monkeypatch):
    import json as _json
    from stormwatch.push import send_push
    monkeypatch.setenv("PUSH_SECRET", "x")
    monkeypatch.setenv("PUSH_SUBSCRIPTIONS", '{"endpoint": "https://web.push.apple.com/a", "keys": {}}')
    sent = []
    long_es = "Línea con acentos: tormenta próxima, ráfagas y lluvia. " * 60
    send_push("STORM WARNING", "Line " * 600, send=lambda sub, p: sent.append(p),
              fetch_signups=lambda s: [], spanish=("AVISO DE TORMENTA", long_es))
    msg = _json.loads(sent[0])
    assert msg["web_push"] == 8030 and msg["notification"]["title"] == "STORM WARNING"
    assert msg["notification"]["navigate"].startswith("https://")
    assert len(sent[0].encode()) < 3800          # Web Push allows about 4 KB after encryption


def test_inputs_set_too_rarely_are_left_out_of_training():
    import random
    from stormwatch import predictor as P
    random.seed(3)
    start = P.TEST_FROM - timedelta(days=900)
    rows = [{"horizon": "next12", "t0": (start + timedelta(hours=24 * i)).isoformat(), "rules": 0,
             "signal": (x := random.random()), "storm": int(random.random() < x * 0.5),
             "never": 0.0, "odd_thunder": 1.0 if i % 100 == 0 else 0.0} for i in range(1200)]
    assert P.too_rare(rows, ["signal", "never", "odd_thunder"]) == ["odd_thunder"]
    model, report = P.train_and_test(rows, learners=("logistic",))
    assert "odd_thunder" not in model["horizons"]["next12"]["names"] and "odd_thunder" in P.report_md(report)


def test_live_model_has_no_input_it_hardly_ever_saw():
    from stormwatch import predictor as P
    for part in ("horizons", "backup", "basic"):
        names = P.load_model()[part]["next12"]["names"]
        assert "ecmwf_ifs025_thunder" not in names and "icon_seamless_thunder" in names


def test_a_jump_in_the_chance_is_logged_with_what_changed(tmp_path):
    import json
    from stormwatch.__main__ import append_log
    st = lambda chance, rain: {"level": "watch", "predictor": {"next12": {"chance": chance}},
                               "predictor_inputs": {"next12": {"gfs_rain": rain, "season_sin": 0.1}}}
    now = datetime(2026, 12, 22, 23, tzinfo=timezone.utc)
    p = tmp_path / "log.jsonl"
    append_log(p, st(0.5, 0.2), now, previous=st(0.8, 0.9))
    append_log(p, st(0.5, 0.2), now, previous=st(0.52, 0.9))
    append_log(p, st(0.5, 0.2), now, previous={})
    rows = [json.loads(x) for x in p.read_text().splitlines()]
    assert rows[0]["own_changed"] == {"gfs_rain": [0.9, 0.2]} and all("own_changed" not in r for r in rows[1:])


def test_area_forecasts_are_fetched_again_when_a_new_model_run_arrives(monkeypatch):
    from stormwatch import ingredients as G
    calls = []
    monkeypatch.setattr(G, "fetch_area", lambda cfg, m, s: calls.append(m) or {})
    monkeypatch.setattr(G, "fetch_previous_run", lambda cfg, m, s: {})
    now = datetime(2026, 12, 22, 22, 25, tzinfo=timezone.utc)
    home = lambda rain: {m: {datetime(2026, 12, 23, h, tzinfo=timezone.utc): {"cape": 500.0, "precipitation": rain}
                             for h in (0, 3, 6)} for m in G.MODELS}
    first = G.fetch_extras(Config(), None, now, None, home(0.2))
    n = len(calls)
    later = lambda minutes, rain: G.fetch_extras(Config(), None, now + timedelta(minutes=minutes), {"extras": first}, home(rain))
    assert later(30, 0.2) is first and later(5, 7.0) is first and len(calls) == n      # same run, or only just fetched
    assert later(30, 7.0) is not first and len(calls) == 2 * n                         # a new run
    assert later(61, 0.2) is not first


def test_no_calm_spell_ahead_still_gives_an_alert_text():
    from stormwatch.alerts import message
    from stormwatch.assess import assess
    from stormwatch.weather import calm_spells
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    hours = _hours(now, 48, over={h: {"rain_mm": 2.0} for h in range(48)})
    calm = calm_spells(hours, [], CFG, now)
    assert not calm["now"] and not calm["next_start"]
    for lang, words in (("en", "no calm spell in the next 48 h"), ("es", "ni un rato de calma")):
        r = assess(None, None, None, CFG, weather={"hours": hours, "calm": calm}, lang=lang)
        assert words in message("STORM WARNING", r["lines"])


def test_metoffice_waits_for_the_near_files_and_replaces_a_bad_copy(monkeypatch):
    from stormwatch import metoffice as M
    run = datetime(2026, 12, 23, tzinfo=timezone.utc)
    now = run + timedelta(minutes=6)
    name = lambda r, end: (f"{M.PREFIX}/{r:%Y/%m/%d}/T{r:%H%M}Z/{end:%Y%m%dT%H%MZ}-B{r:%Y%m%dT%H%MZ}"
                           "-lightning_flash_accumulation-PT03H.nc")
    files = {}
    put = lambda r, leads: files.setdefault(r, []).extend(name(r, r + timedelta(hours=h)) for h in leads)

    class Bucket:
        def get(self, url, timeout=None, params=None):
            class R:
                content = b""
                raise_for_status = staticmethod(lambda: None)
                text = "".join(f"<Key>{k}</Key>" for ks in files.values() for k in ks
                               if params and k.startswith(params["prefix"]))
            return R
    monkeypatch.setattr(M, "read_chances", lambda *a: {"chance": 0.5, "near": 0.6, "site_km": 3})
    old = run - timedelta(hours=6)
    put(old, range(3, 49, 3))
    put(run, range(264, 350, 3))                       # only the files for early January are up
    assert M.latest_run(now, Bucket())[0] == old
    put(run, range(3, 46, 3))
    got = M.fetch_metoffice(CFG, now, Bucket())
    assert got["run"] == run.isoformat() and len(got["windows"]) == 15 and got["windows"][0]["start"] == run.isoformat()
    bad = {"run": run.isoformat(), "windows": [{"start": "2027-01-03T00:00:00+00:00", "end": "2027-01-03T03:00:00+00:00",
                                                "chance": 0.0, "near": 0.0}]}
    assert M.fetch_metoffice(CFG, now, Bucket(), previous=bad)["windows"] == got["windows"]
    assert M.fetch_metoffice(CFG, now, Bucket(), previous=got)["windows"] == got["windows"]


def test_training_rows_need_a_forecast_and_new_ones_join_the_saved(monkeypatch):
    from datetime import date
    from stormwatch import predictor as P, replay
    day = lambda d: datetime(2023, 12, d, tzinfo=timezone.utc)
    quiet = {"cape": 0.0, "lifted_index": None, "precipitation": 0.0, "weather_code": 3}
    slots = [day(1) + timedelta(hours=3 * i) for i in range(8 * 30)]
    asked = []
    monkeypatch.setattr(P, "fetch_truth", lambda a, b, s: ({slots[60]}, set(slots)))
    monkeypatch.setattr(P, "fetch_observations", lambda a, b, s: ({}, {}))
    monkeypatch.setattr(P, "fetch_model", lambda m, lead, a, b, s, extra=False: asked.append(lead) or {})
    monkeypatch.setattr(P, "windows_from_hourly", lambda x: {t: quiet for t in slots})
    monkeypatch.setattr(replay, "fetch_area", lambda *a: {t: quiet for t in slots})
    rows = P.build_rows(date(2023, 12, 1), date(2023, 12, 20), None)
    assert {r["horizon"] for r in rows} == {"next12"} and set(asked) == {"short"}       # no day-ahead archive in 2023
    r = lambda t, v: {"t0": t.isoformat(), "horizon": "next12", "v": v}
    got = P.merge_rows([r(day(1), 1), r(day(2), 1), r(day(3), 1)], [r(day(2), 2), r(day(3), 2), r(day(4), 2)])
    assert [x["v"] for x in got] == [1, 2, 2, 2]


def test_archive_requests_retry_when_it_hangs(monkeypatch):
    import requests as rq
    from stormwatch import replay
    monkeypatch.setattr(replay.time, "sleep", lambda s: None)

    class S:
        n = 0
        def get(self, url, params=None, timeout=None):
            self.n += 1
            if self.n == 1:
                raise rq.Timeout("slow")
            class R:
                status_code = 429 if self.n == 2 else 200
                raise_for_status = staticmethod(lambda: None)
            return R
    s = S()
    assert replay.get_archive(s, "u", {}).status_code == 200 and s.n == 3


def test_steering_run_step_and_ranges():
    from stormwatch.steering import LEVELS, byte_ranges, run_and_step
    run, step = run_and_step(datetime(2026, 12, 26, 17, 5, tzinfo=timezone.utc))
    assert (run.day, run.hour, step) == (26, 6, 12)
    run, step = run_and_step(datetime(2026, 12, 26, 0, 10, tzinfo=timezone.utc), older=1)      # previous day, one run back
    assert (run.day, run.hour, step) == (25, 6, 18)
    names = [f"{v}:{lev}" for lev in LEVELS for v in ("UGRD", "VGRD")] + ["CAPE:surface"]
    index = "\n".join(f"{i + 1}:{i * 100}:d=2026122606:{n}:12 hour fcst:" for i, n in enumerate(names))
    spans = byte_ranges(index)
    assert len(spans) == 18 and spans[0] == (0, 99) and spans[9] == (100, 199)      # all U first, then all V


def test_steering_follows_the_wind_and_the_lightning():
    import numpy as np
    from stormwatch.steering import LEVELS, lightning_motion, path, steer
    cfg = Config(lat=-34.9, lon=-56.2)
    winds = np.zeros((2, len(LEVELS), 15, 19))
    winds[0] = 60.0                                           # wind from the west at every height
    lat, lon = np.array([-34.9, -34.85, -34.95]), np.array([-58.0, -58.05, -57.95])         # about 140 km west
    storm = lambda: {"lat": -34.9, "lon": -58.0, "nearest_km": 141.0, "flashes": 3, "eta_hours": None}
    none = np.empty(0)
    s = storm()
    got = steer([s], [(lat, lon)], none, none, 2 / 3, winds, cfg)
    assert 2 < got["eta_hours"] < 4 and got["km"] < 60 and s["closing_kmh"] > 5
    s = storm()
    got = steer([s], [(lat, lon)], none, none, 2 / 3, -winds, cfg)                          # now it blows away
    assert got["eta_hours"] is None and got["km"] > 100 and s["closing_kmh"] <= 5
    assert steer([], [], none, none, 2 / 3, winds, cfg) == {"km": None, "eta_hours": None}
    rng = np.random.default_rng(0)
    a, b = rng.normal(-34.9, 0.15, 60), rng.normal(-58.0, 0.15, 60)
    east, north = lightning_motion(a, b, a, b - 0.4, 2 / 3)                                 # moved 0.4 degrees east
    assert 45 < east < 65 and abs(north) < 8
    eta, near = path(np.array([-90.0]), np.array([0.0]), np.array([30.0, 0.0]), 30, 3)
    assert abs(eta - 2) < 1e-6 and near < 1


def test_storm_path_decides_growth_and_arrival_warnings():
    growing = {"km": [60, 150], "now": [0, 40], "before": [0, 12]}
    level = lambda x: assess(None, None, x, CFG)["level"]
    storm = {"nearest_km": 120.0, "direction": 250, "flashes": 40, "eta_hours": None, "closing_kmh": 2, "speed_kmh": 60}
    with_storm = lambda path, g=growing: {"storms": [storm], "growth": g, "path": path}
    calm = {"km": [60, 150], "now": [0, 5], "before": [0, 9]}
    assert level(with_storm(None)) == "warning"                               # no winds: the plain growth rule
    assert level(with_storm({"km": 80.0, "eta_hours": None})) == "warning"    # growing and passing close
    assert level(with_storm({"km": 130.0, "eta_hours": None})) == "clear"     # growing but passing far away
    assert level(with_storm({"km": 10.0, "eta_hours": 2.5}, calm)) == "warning"     # on its way
    assert level(with_storm({"km": 10.0, "eta_hours": 5.0}, calm)) == "clear"
    near = {"km": [60, 150], "now": [4, 40], "before": [0, 12]}
    assert level(with_storm({"km": 130.0, "eta_hours": None}, near)) == "imminent"  # close lightning always counts
    es = assess(None, None, with_storm({"km": 10.0, "eta_hours": 2.5}, calm), CFG, lang="es")["lines"]
    assert any("2,5 h" in x for x in es)


def test_tracker_works_without_winds(monkeypatch):
    import numpy as np
    from stormwatch import lightning as li
    lat, lon = np.full(5, CFG.lat), np.full(5, CFG.lon - 1.5)

    def window(start, end, cfg, session, with_times=False):
        stamps = np.full(5, end.timestamp() - 60)
        return (lat, lon, 90, stamps) if with_times else (lat, lon, 30)

    def broken(now, session):
        raise RuntimeError("no winds")
    monkeypatch.setattr(li, "fetch_window", window)
    monkeypatch.setattr(li, "predictor_lightning", lambda *a: {})
    monkeypatch.setattr(li, "fetch_winds", broken)
    got = li.fetch_lightning(CFG)
    assert got["path"] is None and str(got["path_error"]) == "no winds" and len(got["storms"]) == 1


def _google_points(mm=1.0, hours=range(1, 49)):
    from stormwatch import weathernext as W
    return {n: {h: [mm / 1000] * len(W.BANDS) for h in hours} for n in W.AREA}


def test_weathernext_reads_the_table_and_makes_inputs_for_both_questions():
    from stormwatch import weathernext as W
    run = datetime(2026, 12, 28, 6, tzinfo=timezone.utc)
    pts = {n: (-34.9 + a, -56.2 + b) for n, (a, b) in W.AREA.items()}
    table = [["id", "longitude", "latitude", "time", *W.BANDS]]
    for n, (la, lo) in pts.items():
        for h in range(1, 49):
            wet = 0.004 if n == "w" and h == 20 else None if h == 30 else 0.0
            table.append([f"202612280600_{run + timedelta(hours=h):%Y%m%d%H%M}", lo + 0.03, la - 0.03, 0, *[wet] * len(W.BANDS)])
    points = W.parse_table(table, run, pts)
    f = W.rain_inputs(points, 9)                                   # 15:00: the rain west of home comes at 02:00
    assert f["next12"]["wn3_total_p90_area"] > 0.5 and f["next12"]["wn3_total_p90_sum"] == 0
    assert f["tomorrow"]["wn3_total_p90_area"] == 0                # one missing hour is fine
    assert W.rain_inputs(points, 15) is None                       # not enough hours left
    assert W.parse_table(table, run + timedelta(hours=1), pts) == {}


def test_weathernext_live_reuse_outage_and_privacy():
    import json
    from stormwatch import weathernext as W
    now, asked = datetime(2026, 12, 28, 15, 30, tzinfo=timezone.utc), []
    def read(run):
        asked.append(run.hour)
        return _google_points() if run.hour != 8 else {}           # the 08:00 run is not out yet
    got = W.fetch_weathernext(Config(), now=now, key="k", read=read)
    assert asked == [8, 7] and got["block"]["run"].startswith("2026-12-28T07")
    assert set(got["block"]) == {"run", "sealed"} and "0.001" not in json.dumps(got["block"])
    assert W.fetch_weathernext(Config(), now=now, key="k", read=lambda r: {}, previous=got["block"])["inputs"] == got["inputs"]
    def down(run):
        raise OSError("project 123")
    later = W.fetch_weathernext(Config(), now=now + timedelta(hours=3), key="k", read=down, previous=got["block"])
    assert later["block"] is got["block"]                          # still covers the next 36 hours
    for kw in ({"now": now + timedelta(hours=8), "previous": got["block"]}, {"now": now, "previous": got["block"], "key": "new"}):
        try:
            W.fetch_weathernext(Config(), **{"key": "k", **kw}, read=down)
            assert False, "an old or unreadable copy must not be used"
        except RuntimeError as e:
            assert "123" not in str(e)
    assert W.fetch_weathernext(Config(), now=now, key="") is None


def test_predictor_uses_todays_model_when_google_is_missing_and_never_publishes_its_inputs():
    from stormwatch import predictor as P
    now = datetime(2026, 12, 20, 3, tzinfo=timezone.utc)
    raw = {m: {} for m in P.MODELS + P.DAY1_MODELS}
    m = lambda names, bias: {"names": names, "mean": [0] * len(names), "std": [1] * len(names),
                             "weights": [1] * len(names), "bias": bias, "alert_cut": 0.3}
    model = {"trained": "t", "horizons": {"tomorrow": m(["season_sin", "air_cape_up", "wn3_total_mean_sum"], 3)},
             "backup": {"tomorrow": m(["season_sin", "air_cape_up"], 0)}, "basic": {"tomorrow": m(["season_sin"], -3)}}
    air, google, seen = {"clear_up": 0.9, "CAPE_up": 900.0}, {"tomorrow": {"wn3_total_mean_sum": 0.123}}, {}
    ask = lambda **kw: P.live_chances({"raw": raw}, {}, now, model=model, **kw)["tomorrow"]
    full, backup, basic = ask(air=air, google=google, inputs=seen), ask(air=air), ask(google=google)
    assert full["chance"] > backup["chance"] > basic["chance"]
    assert backup["backup"] and basic["basic"] and "backup" not in full
    assert set(seen["tomorrow"]) == {"season_sin", "air_cape_up"}


def test_training_keeps_every_year_in_the_backup():
    import random
    from stormwatch import predictor as P
    random.seed(4)
    start = P.TEST_FROM - timedelta(days=900)
    rows, history = [], {}
    for i in range(1200):
        t, x = start + timedelta(hours=24 * i), random.random()
        rows.append({"horizon": "next12", "t0": t.isoformat(), "storm": int(random.random() < x * 0.5), "rules": 0,
                     "signal": random.random()})
        if i > 300:
            history[t.strftime("%Y-%m-%dT%H:%M")] = {"next12": {"wn3_total_mean_sum": x}, "tomorrow": {}}
    model, report = P.train_and_test(P.add_weathernext(rows, history), learners=("logistic",))
    assert model["horizons"]["next12"]["names"] == ["rules", "signal", "wn3_total_mean_sum"]
    assert model["backup"]["next12"]["names"] == ["rules", "signal"]
    r = report["next12"]
    assert r["predictor"]["brier_skill"] > r["without_google"]["predictor"]["brier_skill"]
    assert "Without Google's WeatherNext 3" in P.report_md(report)


NEAR = {"nearest_km": 67.4, "direction": 315, "flashes": 500, "eta_hours": None, "speed_kmh": 52, "path_km": 33.0}
FAR = {"nearest_km": 316.0, "direction": 266, "flashes": 46, "eta_hours": 7.81, "speed_kmh": 39, "path_km": 199.0}
NIGHT = datetime(2026, 12, 30, 2, 26, tzinfo=timezone.utc)        # 23:26 in Montevideo


def _head(level, storms, lang="en", **sources):
    from stormwatch.headline import headline
    strike = sources.pop("strike", None)
    title, lines = headline(level, {"lightning": {"storms": storms, "nearest_strike": strike}, **sources}, CFG, lang, NIGHT)
    return title, " ".join(lines)


def test_imminent_alert_never_borrows_a_far_storms_time():
    title, text = _head("imminent", [NEAR, FAR])                  # what went out on Dec 30 2026, with "7.8 h"
    assert title == "STORM IMMINENT: storm close by"
    assert "67 km northwest, no arrival time yet" in text and "within 2 h" in text
    assert "7.8" not in text and "316" not in text
    title, text = _head("imminent", [dict(NEAR, eta_hours=0.97), FAR])         # five minutes later
    assert title.endswith("due within the hour") and "due around 00:30, in about 60 min" in text and "316" not in text


def test_imminent_alert_overhead_other_storm_and_no_storm():
    title, text = _head("imminent", [dict(NEAR, nearest_km=12.0), FAR])
    assert "overhead" in title and "12 km northwest" in text
    title, text = _head("imminent", [dict(NEAR, path_km=67.4), dict(FAR, nearest_km=90.0, eta_hours=0.8)])
    assert "within the hour" in title and "not heading toward you" in text and "Another storm: 90 km west" in text
    title, text = _head("imminent", [], strike={"km": 40, "direction": "north", "minutes_ago": 2})
    assert "close by" in title and "40 km north" in text and "within 2 h" in text
    title, text = _head("imminent", [NEAR], "es")
    assert title.startswith("TORMENTA INMINENTE") and "67 km al noroeste, todavía sin hora de llegada" in text


def test_warning_alert_says_what_to_do_and_when():
    own = lambda c: {"next12": {"chance": c, "alert_at": 0.15}}
    title, text = _head("warning", [FAR], predictor=own(0.93))
    assert title == "STORM WARNING: time to prepare your dog"
    assert "likely in the next 12 hours (93% chance)" in text and "due around 07:15, in about 7.8 h" in text
    _, text = _head("warning", [NEAR, FAR], predictor=own(0.93))
    assert text.index("Nearest storm: 67 km northwest, no arrival time yet") < text.index("Another storm on its way: 316 km west")
    _, text = _head("warning", [], predictor=own(0.2))
    assert "possible in the next 12 hours (20% chance)" in text and "No arrival time yet" in text
    ing = {"windows": [{"start": NIGHT + timedelta(hours=6, minutes=34), "models": ["icon_seamless"]}]}
    assert "from about 06:00" in _head("warning", [], ingredients=ing)[1]
    title, text = _head("warning", [FAR], "es", predictor=own(0.93))
    assert "tu perro" in title and "en unas 7,8 h" in text


def test_alert_wording_keeps_reminders_and_falls_back():
    from stormwatch.alerts import REMIND, TITLES, wording
    r = {"lines": ["everything"]}
    assert wording(REMIND + TITLES["imminent"], r, ("T", ["a"]), "es") == ("Sigue vigente: T", ["a"])
    assert wording(TITLES["warning"], r, None, "es") == ("AVISO DE TORMENTA: hora de preparar a tu perro", ["everything"])
    assert wording(TITLES["clear"], r, None) == (TITLES["clear"], ["everything"])


def test_heads_up_a_day_before():
    from stormwatch.alerts import decide, heads_up_due
    from stormwatch.headline import heads_up
    noon = datetime(2026, 12, 29, 15, tzinfo=timezone.utc)                     # 12:00 in Montevideo
    due = lambda level="clear", chance=0.3, now=noon, state=None: heads_up_due(level, chance, now, state or {}, CFG)
    assert due() and due("watch") and not due(chance=0.24) and not due(chance=None)
    assert not due("warning") and not due("imminent") and not due(state={"alerted_level": "warning"})
    assert not due(now=noon + timedelta(hours=14)) and due(now=noon + timedelta(hours=19))      # 02:00 no, 07:00 yes
    sent = {"tomorrow_alert_at": noon.isoformat()}
    assert not due(now=noon + timedelta(hours=8), state=sent) and due(now=noon + timedelta(hours=20), state=sent)
    assert decide("clear", noon, sent)[1]["tomorrow_alert_at"]                                   # the levels keep it
    ing = {"ingredients": {"windows": [{"start": noon + timedelta(hours=3), "models": ["x"]},
                                       {"start": noon + timedelta(hours=18), "models": ["x"]}]}}
    title, lines = heads_up(0.98, ing, CFG, now=noon)
    assert title.startswith("STORM HEADS-UP") and "likely (98% chance) between Wed 00:00 and Thu 00:00" in lines[0]
    assert "about Wed 06:00" in lines[1]
    assert "posible (30%" in heads_up(0.3, {}, CFG, "es", noon)[1][0]


def test_heads_up_is_sent_once_by_the_live_check(monkeypatch, tmp_path):
    import json
    from stormwatch import __main__ as M
    for name in dir(M):
        if name.startswith("fetch_"):
            monkeypatch.setattr(M, name, lambda *a, **k: None)
    monkeypatch.setattr(M, "live_chances", lambda *a, **k: {"tomorrow": {"chance": 0.6, "alert_at": 0.33}})
    monkeypatch.setattr(M, "Config", lambda: Config(tomorrow_alert_hours=(0, 24)))
    monkeypatch.setattr(M, "send_whatsapp", lambda t: False)
    monkeypatch.setattr(M, "send_care_reminders", lambda: 0)
    sent = []
    monkeypatch.setattr(M, "send_push", lambda title, body, spanish=None: sent.append((title, spanish[0])) or 1)
    args = ["--state", str(tmp_path / "s.json"), "--out", str(tmp_path / "o.json"), "--notify"]
    assert M.main(args) == 0 and M.main(args) == 0
    assert len(sent) == 1 and sent[0][0].startswith("STORM HEADS-UP") and sent[0][1].startswith("TORMENTA A LA VISTA")
    assert json.loads((tmp_path / "s.json").read_text())["tomorrow_alert_at"]
