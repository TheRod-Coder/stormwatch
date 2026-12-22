"""Pet care reminders (medication, food, baths), sent to each family's phones.

The sign-up service holds the reminders encrypted, so nothing here can read them: it passes the scrambled text on, and
the phone opens it. This repository's logs and outlook are public, so never print or raise anything about a family."""
import json
import os

import requests

from .push import declarative, list_token, web_push_sender

TTL_SECONDS = 24 * 3600
FALLBACK = {"title": "Pet care reminder", "body": "Open Stormwatch to see what's due.",
            "title_es": "Recordatorio de cuidados", "body_es": "Abrí Stormwatch para ver qué toca."}


def send_care_reminders(send=None, session=None):
    """Send what is due. Returns how many reminders reached at least one phone."""
    secret, url = os.environ.get("PUSH_SECRET"), os.environ.get("SIGNUP_URL")
    if not secret or not url:
        return 0
    http = session or requests
    headers = {"Authorization": "Bearer " + list_token(secret)}
    base = url.rstrip("/") + "/care/"

    def tell(action, **body):
        r = http.post(base + action, json=body, headers=headers, timeout=30)
        r.raise_for_status()

    r = http.get(base + "due", headers=headers, timeout=30)
    if r.status_code == 404:        # the service has not been redeployed with pet care yet
        return 0
    r.raise_for_status()
    families = r.json()
    if families and send is None:
        send = web_push_sender(secret, TTL_SECONDS)
    delivered = failed = 0
    for family in families:
        gone = set()
        for item in family["due"]:
            # Mark it as sent first: if marking fails, nothing goes out and the next check tries again,
            # instead of the same reminder arriving every 5 minutes.
            try:
                tell("claim", id=family["id"], r=item["r"])
            except requests.RequestException:
                failed += 1
                continue
            payload = json.dumps({**declarative(FALLBACK["title"], FALLBACK["body"]), **FALLBACK, "care": item["x"], "ref": item["r"]}, ensure_ascii=False)
            reached = 0
            for sub in family["phones"]:
                if sub["endpoint"] in gone:
                    continue
                try:
                    send(sub, payload)
                    reached += 1
                except Exception as e:
                    if getattr(getattr(e, "response", None), "status_code", None) in (404, 410):
                        gone.add(sub["endpoint"])       # that phone turned alerts off or removed the app
                    else:
                        failed += 1
            if reached:
                delivered += 1
            else:
                try:
                    tell("release", id=family["id"], r=item["r"])
                except requests.RequestException:
                    failed += 1
        for endpoint in gone:
            try:
                tell("gone", id=family["id"], endpoint=endpoint)
            except requests.RequestException:
                pass
    if failed:
        raise RuntimeError(f"{failed} could not be sent")
    return delivered
