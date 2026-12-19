"""Push alerts to the phone through the home screen web app (Web Push, free).

Two GitHub secrets, both set once by hand:
- PUSH_SECRET: any long random text. The signing key is made from it, so there is
  no key file to keep. Changing it means enabling alerts on the phone again.
- PUSH_SUBSCRIPTIONS: what the web app shows after "Enable storm alerts".
  For more than one phone, put one per line.
Without them, nothing is sent."""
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


def push_public_key():
    secret = os.environ.get("PUSH_SECRET")
    return public_key(secret) if secret else None


def send_push(title, body, send=None):
    """Send to every phone. Returns how many got it; raises if any failed."""
    secret = os.environ.get("PUSH_SECRET")
    subs = parse_subscriptions(os.environ.get("PUSH_SUBSCRIPTIONS"))
    if not secret or not subs:
        print("[push not sent: phone alerts are not set up]")
        return 0
    if send is None:
        from py_vapid import Vapid02
        from pywebpush import webpush
        vapid = Vapid02(private_key=private_key(secret))

        def send(sub, payload):
            webpush(sub, payload, vapid_private_key=vapid, vapid_claims={"sub": CONTACT, "exp": int(time.time()) + 3600},
                    ttl=TTL_SECONDS, headers={"Urgency": "high"}, timeout=30)

    payload = json.dumps({"title": title, "body": body})
    sent, failures = 0, []
    for i, sub in enumerate(subs, 1):
        try:
            send(sub, payload)
            sent += 1
        except Exception as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in (404, 410):
                failures.append(f"phone {i} is no longer subscribed: open the app, tap Enable storm alerts "
                                "and update PUSH_SUBSCRIPTIONS")
            else:
                failures.append(f"phone {i}: {e}")
    if failures:
        raise RuntimeError("; ".join(failures))
    return sent
