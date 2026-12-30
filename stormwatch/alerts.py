"""Decide when to send a WhatsApp alert, without flooding the phone.

Rules:
- Alert when the level rises above the last level we alerted about.
- Alert "all clear" when it falls back to clear after a warning or imminent alert.
- The alerted level only steps down after the level has stayed lower for 30 minutes,
  so a storm that flickers in and out does not send a message every 5 minutes,
  but a warning that comes back after a real lull alerts again.
- A warning or imminent alert is repeated every 6 hours while it lasts, so a long
  stormy day never goes quiet on the phone."""
from datetime import datetime, timedelta

from .assess import LEVELS

STEP_DOWN_AFTER = timedelta(minutes=30)
REMIND_AFTER = timedelta(hours=6)
REMIND = "Still on: "
REMIND_ES = "Sigue vigente: "
TITLES = {
    "watch": "Storm watch: storms possible in the next 12 to 48 hours",
    "warning": "STORM WARNING: time to prepare your dog",
    "imminent": "STORM IMMINENT: storm close by",
    "clear": "All clear: the storm has passed",
}
TITLES_ES = {
    "watch": "Atención: posibles tormentas en las próximas 12 a 48 horas",
    "warning": "AVISO DE TORMENTA: hora de preparar a tu perro",
    "imminent": "TORMENTA INMINENTE: tormenta muy cerca",
    "clear": "Todo tranquilo: la tormenta ya pasó",
}


def spanish_title(title):
    if title.startswith(REMIND):
        return REMIND_ES + spanish_title(title[len(REMIND):])
    return next((TITLES_ES[k] for k, v in TITLES.items() if v == title), title)


def decide(level, now, state):
    """Return (message title or None, new state). now is a timezone-aware datetime."""
    state = dict(state or {})
    alerted = state.get("alerted_level", "clear")
    rank, alerted_rank = LEVELS.index(level), LEVELS.index(alerted)
    title = None

    if rank > alerted_rank:
        title = TITLES[level]
        state["alerted_level"] = level
        state.pop("lower_since", None)
    elif rank < alerted_rank:
        since = state.get("lower_since")
        since = datetime.fromisoformat(since) if since else now
        state["lower_since"] = since.isoformat()
        if now - since >= STEP_DOWN_AFTER:
            if level == "clear" and alerted in ("warning", "imminent"):
                title = TITLES["clear"]
            state["alerted_level"] = level
            state.pop("lower_since", None)
    else:
        state.pop("lower_since", None)
        last = (state.get("last_alert") or {}).get("at")
        if level in ("warning", "imminent") and last and \
                now - datetime.fromisoformat(last) >= REMIND_AFTER:
            title = REMIND + TITLES[level]
    return title, state


def wording(title, result, head, lang="en"):
    """(title, lines) to send. head is headline()'s (title, lines) for this level, or None: then the general
    title and the whole outlook go out."""
    es = lang == "es"
    if not head:
        return (spanish_title(title) if es else title), result["lines"]
    repeat = (REMIND_ES if es else REMIND) if title.startswith(REMIND) else ""
    return repeat + head[0], head[1]


def message(title, lines):
    return "*" + title + "*\n" + "\n".join("- " + line for line in lines)
