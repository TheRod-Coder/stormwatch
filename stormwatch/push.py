"""Push alerts to the phone through the home screen web app (Web Push, free).

Two GitHub secrets, both set once by hand:
- PUSH_SECRET: any long random text. The signing key is made from it, so there is
  no key file to keep. Changing it means enabling alerts on the phone again.
- PUSH_SUBSCRIPTIONS: what the web app shows after "Enable storm alerts".
  For more than one phone, put one per line.
Without them, nothing is sent.

Anyone else signs up from the app through the sign-up service (signup/, Cloudflare Workers). When
SIGNUP_URL is set, the check also sends to every phone saved there, and drops phones that are gone."""
import base64
import hashlib
import json
import os
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

# Apple asks for a contact in every push; the site address is enough (no path allowed).
CONTACT = "https://therod-coder.github.io"
P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
TTL_SECONDS = 3 * 3600  # an alert that waited 3 hours in Apple's queue is stale

MAX_BODY = 1000       # both languages and the fallback must fit in one push (about 4 KB)
SITE = "https://therod-coder.github.io/stormwatch/"
FALLBACK_BODY = 300


def declarative(title, body):
    """iPhone's Declarative Web Push (iOS 18.4+): the phone shows this notification by itself if the app's
    background code fails to show one, so an alert can't be lost on the phone. Other browsers ignore it."""
    return {"web_push": 8030, "notification": {"title": title, "body": body[:FALLBACK_BODY], "navigate": SITE}}


def private_key(secret):
    n = int.from_bytes(hashlib.sha256(("stormwatch-push:" + secret).encode()).digest(), "big")
    return ec.derive_private_key(n % (P256_ORDER - 1) + 1, ec.SECP256R1())


def public_key(secret):
    """The key the web app needs to subscribe (base64url, uncompressed point)."""
    raw = private_key(secret).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def parse_subscriptions(text):
    """Accept one JSON subscription, a JSON list, or one JSON object per line."""
    text = (text or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]


def list_token(secret):
    """The token the sign-up service wants before it lists phones (also set by the deploy workflow)."""
    return hashlib.sha256(("stormwatch-list:" + secret).encode()).hexdigest()


def signed_up(secret, session=None):
    """Phones saved in the sign-up service, or [] when it isn't set up."""
    url = os.environ.get("SIGNUP_URL")
    if not url:
        return []
    import requests
    r = (session or requests).get(url.rstrip("/") + "/subscriptions", timeout=30,
                                  headers={"Authorization": "Bearer " + list_token(secret)})
    r.raise_for_status()
    return r.json()


def forget(secret, endpoint, session=None):
    url = os.environ.get("SIGNUP_URL")
    if url:
        import requests
        (session or requests).delete(url.rstrip("/") + "/subscriptions", json={"endpoint": endpoint}, timeout=30,
                                     headers={"Authorization": "Bearer " + list_token(secret)})


def web_push_sender(secret, ttl=TTL_SECONDS):
    """A function that sends one payload to one phone, signed with our key."""
    from py_vapid import Vapid02
    from pywebpush import webpush
    vapid = Vapid02(private_key=private_key(secret))

    def send(sub, payload):
        webpush(sub, payload, vapid_private_key=vapid, vapid_claims={"sub": CONTACT, "exp": int(time.time()) + 3600},
                ttl=ttl, headers={"Urgency": "high"}, timeout=30)
    return send


def push_public_key():
    secret = os.environ.get("PUSH_SECRET")
    return public_key(secret) if secret else None


def send_push(title, body, send=None, fetch_signups=signed_up, drop=forget, spanish=None):
    """Send to every phone. Returns how many got it; raises if any failed.
    spanish is an optional (title, body); each phone shows the language it is set to."""
    secret = os.environ.get("PUSH_SECRET")
    own = parse_subscriptions(os.environ.get("PUSH_SUBSCRIPTIONS"))
    problems = []
    others = []
    if secret:
        try:
            others = fetch_signups(secret)
        except Exception as e:
            problems.append(f"sign-up list unavailable ({type(e).__name__})")
    seen, subs = set(), []
    for sub, from_signup in [(x, False) for x in own] + [(x, True) for x in others]:
        if sub.get("endpoint") and sub["endpoint"] not in seen:
            seen.add(sub["endpoint"])
            subs.append((sub, from_signup))
    print(f"[push: {len(own)} phone(s) in PUSH_SUBSCRIPTIONS, {len(others)} signed up, {len(subs)} different]")
    if not secret or not subs:
        print("[push not sent: phone alerts are not set up]")
        return 0
    if send is None:
        send = web_push_sender(secret)

    message = {**declarative(title, body), "title": title, "body": body[:MAX_BODY]}
    if spanish:
        message.update(title_es=spanish[0], body_es=spanish[1][:MAX_BODY])
    payload = json.dumps(message, ensure_ascii=False)
    sent, failures, gone = 0, problems, 0
    for i, (sub, from_signup) in enumerate(subs, 1):
        try:
            send(sub, payload)
            sent += 1
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in (404, 410) and from_signup:
                gone += 1                       # that phone turned alerts off or removed the app
                try:
                    drop(secret, sub["endpoint"])
                except Exception:
                    pass
            elif status in (404, 410):
                failures.append(f"phone {i} is no longer subscribed: open the app, tap Enable storm alerts "
                                "and update PUSH_SUBSCRIPTIONS")
            elif from_signup:
                failures.append(f"a signed-up phone: {type(e).__name__}")
            else:
                failures.append(f"phone {i}: {e}")
    if gone:
        print(f"[{gone} signed-up phone(s) no longer subscribed; removed]")
    if failures:
        raise RuntimeError("; ".join(failures))
    return sent
