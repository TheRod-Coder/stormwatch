from datetime import datetime, timedelta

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
