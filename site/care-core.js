// Pet care: the sums, the reminders and the encryption. No page or phone access here, so the page, the alert
// worker (sw.js) and the tests all share it.
(function (root) {
  const DAY = 86400000, REMIND_HOUR = 9;

  // ---- Days, written as "2026-12-31" in the phone's own time zone.
  const pad = n => String(n).padStart(2, "0");
  const dayOf = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const atHour = (day, h) => { const [y, m, d] = day.split("-").map(Number); return new Date(y, m - 1, d, h); };
  const addDays = (day, n) => { const d = atHour(day, 12); d.setDate(d.getDate() + n); return dayOf(d); };
  const daysBetween = (a, b) => Math.round((atHour(b, 12) - atHour(a, 12)) / DAY);

  // "1.5", "1,5", "1/2", "½" and "1½" all work. Anything else is NaN.
  function parseNumber(text) {
    const s = String(text).trim().replace(",", ".").replace(/(\d*)\s*([½¼¾])/, (_, w, f) =>
      String(Number(w || 0) + { "½": 0.5, "¼": 0.25, "¾": 0.75 }[f]));
    const frac = s.match(/^(?:(\d+)\s+)?(\d+)\/(\d+)$/);
    if (frac) return Number(frac[3]) ? Number(frac[1] || 0) + frac[2] / frac[3] : NaN;
    return /^\d+(\.\d+)?$|^\.\d+$/.test(s) ? Number(s) : NaN;
  }

  // ---- Medication and food. `left` is what was there on the day `at`, before that day's doses.
  // Tablets are counted in tablets; syrup and drops in ml; food in kg.
  function perDay(item) {
    if (item.type === "food") return item.grams / 1000;
    const doses = item.doses.reduce((a, b) => a + b, 0);
    return item.unit === "drops" ? doses / item.dropsPerMl : doses;
  }
  function supply(item, today) {
    const use = perDay(item), gone = Math.max(0, daysBetween(item.at, today));
    const left = Math.max(0, item.left - use * gone);
    // The first day without enough for every dose. The small extra absorbs rounding (0.1 + 0.2 > 0.3).
    const runsOut = addDays(item.at, Math.floor(item.left / use + 1e-6));
    return { left, runsOut, days: daysBetween(today, runsOut), buyOn: addDays(runsOut, -item.lead) };
  }
  function bought(item, today, now) {
    return { ...item, left: supply(item, today).left + item.pack, at: today, u: now };
  }
  function bath(item, today) {
    const due = addDays(item.last, item.every);
    return { due, days: daysBetween(today, due) };
  }

  // ---- Two phones can edit at once or offline: for each item the newest edit wins, deletions included.
  function merge(a, b) {
    const items = new Map();
    for (const it of [...a.items, ...b.items]) {
      const old = items.get(it.id);
      if (!old || it.u > old.u) items.set(it.id, it);
    }
    return { v: 1, pet: b.pet.u > a.pet.u ? b.pet : a.pet,
             items: [...items.values()].sort((x, y) => (x.id < y.id ? -1 : 1)) };
  }
  const same = (a, b) => canonical(a) === canonical(b);
  function canonical(x) {
    if (Array.isArray(x)) return "[" + x.map(canonical).join() + "]";
    if (x && typeof x === "object") return "{" + Object.keys(x).sort().map(k => k + ":" + canonical(x[k])).join() + "}";
    return JSON.stringify(x);
  }

  // ---- Reminders: one `lead` days (3 or more) before something runs out, one 2 days before, one when a bath is due.
  function planReminders(doc, now) {
    const today = dayOf(now), out = [];
    const nextMorning = () => {
      const t = atHour(today, REMIND_HOUR);
      return t > now ? t : atHour(addDays(today, 1), REMIND_HOUR);
    };
    const add = (item, kind, day, about) => {
      const planned = atHour(day, REMIND_HOUR);
      // Already past: next morning. The service sends each (item, kind, date) only once, so this can't repeat.
      out.push({ item, kind, about, t: planned > now ? planned : nextMorning() });
    };
    for (const it of doc.items) {
      if (it.del) continue;
      if (it.type === "bath") { const b = bath(it, today); add(it, "bath", b.due, b.due); continue; }
      const s = supply(it, today);
      if (s.days <= 0) continue;                    // already out: the page says so in red
      const last = addDays(s.runsOut, -2);
      if (last > today) add(it, "buy", s.buyOn, s.runsOut);
      add(it, "last", last, s.runsOut);
    }
    return out;
  }
  function longDay(day, es) {
    return atHour(day, 12).toLocaleDateString(es ? "es-UY" : "en-GB", { weekday: "long", day: "numeric", month: "long" });
  }
  function reminderText(r, pet, es) {
    const who = pet || (es ? "tu mascota" : "your pet"), day = longDay(r.about, es), name = r.item.name;
    if (r.kind === "bath") return es ? { title: `🛁 Baño de ${who}`, body: `Toca el ${day}.` }
                                     : { title: `🛁 Bath time for ${who}`, body: `Due ${day}.` };
    const icon = r.item.type === "food" ? "🥣" : "💊";
    if (r.kind === "buy") return es ? { title: `${icon} Comprar ${name}`, body: `Lo de ${who} no alcanza más allá del ${longDay(addDays(r.about, -1), es)}.` }
                                    : { title: `${icon} Buy ${name}`, body: `${who} has enough until ${longDay(addDays(r.about, -1), es)}.` };
    return es ? { title: `${icon} ${name} se está terminando`, body: `El ${day} ya no alcanza para ${who}. Comprá hoy si podés.` }
              : { title: `${icon} ${name} is almost out`, body: `Not enough for ${who} on ${day}. Buy it today if you can.` };
  }

  // ---- Encryption. The family code is random and lives only on the family's phones and in the link they share
  // (after the #, which browsers never send). The service sees a fingerprint of it and scrambled text.
  const enc = new TextEncoder(), dec = new TextDecoder();
  const b64 = bytes => { let s = ""; for (const b of bytes) s += String.fromCharCode(b);
    return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); };
  const unb64 = s => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), c => c.charCodeAt(0));
  const digest = async text => new Uint8Array(await crypto.subtle.digest("SHA-256", enc.encode(text)));
  const hex = bytes => [...bytes].map(b => b.toString(16).padStart(2, "0")).join("");

  const newCode = () => b64(crypto.getRandomValues(new Uint8Array(24)));       // 32 characters
  function findCode(text) {                                                    // from a link, a message or the bare code
    const m = String(text).match(/#family=([\w-]{32})(?![\w-])/) || String(text).trim().match(/^([\w-]{32})$/);
    return m ? m[1] : null;
  }
  const familyId = async code => hex(await digest("stormwatch-care-id:" + code));
  const aesKey = async code => crypto.subtle.importKey("raw", await digest("stormwatch-care-key:" + code), "AES-GCM",
                                                       false, ["encrypt", "decrypt"]);
  async function seal(code, value) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await aesKey(code),
                                                          enc.encode(JSON.stringify(value))));
    const all = new Uint8Array(12 + ct.length);
    all.set(iv); all.set(ct, 12);
    return b64(all);
  }
  async function open(code, text) {
    const all = unb64(text);
    return JSON.parse(dec.decode(await crypto.subtle.decrypt({ name: "AES-GCM", iv: all.slice(0, 12) },
                                                             await aesKey(code), all.slice(12))));
  }
  // What the service needs to send reminders: when, an opaque reference, and scrambled text for the phone to open.
  async function sealedReminders(code, doc, now) {
    return Promise.all(planReminders(doc, now).sort((a, b) => a.t - b.t).slice(0, 40).map(async r => ({
      t: r.t.getTime(),
      r: hex(await digest(["stormwatch-care-ref", code, r.item.id, r.kind, r.about].join(":"))).slice(0, 16),
      x: await seal(code, { en: reminderText(r, doc.pet.name, false), es: reminderText(r, doc.pet.name, true) }),
    })));
  }

  root.CareCore = { dayOf, addDays, daysBetween, parseNumber, perDay, supply, bought, bath, merge, same, planReminders,
    reminderText, longDay, newCode, findCode, familyId, seal, open, sealedReminders };
})(typeof self !== "undefined" ? self : globalThis);
