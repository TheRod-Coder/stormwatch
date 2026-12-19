"""WhatsApp alerts through CallMeBot (free, personal use, unofficial).

Set CALLMEBOT_PHONE (with country code, e.g. +598...) and CALLMEBOT_APIKEY.
Without them, alerts are only printed."""
import os

import requests

CALLMEBOT_URL = "https://api.callmebot.com/whatsapp.php"


def send_whatsapp(text, session=None):
    phone, key = os.environ.get("CALLMEBOT_PHONE"), os.environ.get("CALLMEBOT_APIKEY")
    if not phone or not key:
        print("[alert not sent: WhatsApp is not set up]\n" + text)
        return False
    s = session or requests
    r = s.get(CALLMEBOT_URL, params={"phone": phone, "text": text, "apikey": key}, timeout=30)
    r.raise_for_status()
    return True
