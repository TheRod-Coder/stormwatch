// Stormwatch sign-up service: stores each phone's push subscription so anyone can turn on alerts
// from the app. Runs on Cloudflare Workers (free plan) with one KV namespace.
//
//   POST   /subscribe      from the web app only: save this phone's subscription
//   POST   /unsubscribe    from the web app only: forget it
//   GET    /subscriptions  for the storm check only (needs LIST_TOKEN): every saved subscription
//   DELETE /subscriptions  for the storm check only: drop one that the push service says is gone
//   POST   /dog, /storm, /nostorm   from the web app only: "my dog is nervous now", "storm here now" or
//                          "the storm you predicted is not here" (an anonymous phone id, the time and the
//                          alert level the app was showing; no location)
//   GET    /dog, /storm, /nostorm   for training only (needs LIST_TOKEN): every saved note of that kind
//
// Pet care (medication, food and baths, shared by a family). The list and the reminder texts arrive encrypted; only
// phones with the family's private link can read them. `id` is a fingerprint of that link's code.
//   POST   /care/get, /care/save, /care/phone, /care/leave   from the web app only
//   GET    /care/due       for the storm check only (needs LIST_TOKEN): reminders to send now, and to which phones
//   POST   /care/claim, /care/release, /care/gone   for the storm check only: mark a reminder as sent, undo that when
//                          no phone could be reached, drop a phone that the push service says is gone

const PUSH_HOSTS = [/(^|\.)push\.apple\.com$/, /^fcm\.googleapis\.com$/, /^android\.googleapis\.com$/,
  /(^|\.)push\.services\.mozilla\.com$/, /(^|\.)notify\.windows\.com$/];
const MAX_SUBSCRIPTIONS = 1000;   // also the most one KV list call returns

const MAX_FAMILIES = 1000;
const MAX_FAMILY_PHONES = 10;
const DAY = 86400;                       // seconds
const FAMILY_TTL = 400 * DAY;            // forgotten after about a year without opening the app
const SEND_WITHIN = 3 * DAY * 1000;      // a reminder this late is no longer sent

export default {
  async fetch(request, env) {
    try {
      return await handle(request, env);
    } catch (e) {          // answer with CORS headers, so the app shows the error instead of "Load failed"
      return new Response(JSON.stringify({ error: "server error: " + (e && e.message || e) }), { status: 500,
        headers: { "Access-Control-Allow-Origin": env.ALLOWED_ORIGIN, "Content-Type": "application/json" } });
    }
  },
};

async function handle(request, env) {
    const url = new URL(request.url);
    const cors = {
      "Access-Control-Allow-Origin": env.ALLOWED_ORIGIN,
      "Access-Control-Allow-Methods": "POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Vary": "Origin",
    };
    const reply = (body, status = 200, headers = cors) =>
      new Response(JSON.stringify(body), { status, headers: { ...headers, "Content-Type": "application/json" } });

    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });

    if (url.pathname === "/subscribe" || url.pathname === "/unsubscribe") {
      if (request.method !== "POST") return reply({ error: "use POST" }, 405);
      if (request.headers.get("Origin") !== env.ALLOWED_ORIGIN) return reply({ error: "not allowed" }, 403);
      const sub = await readSubscription(request);
      if (!sub) return reply({ error: "not a push subscription" }, 400);
      const key = "sub:" + await sha256(sub.endpoint);
      if (url.pathname === "/unsubscribe") {
        await env.SUBS.delete(key);
        return reply({ ok: true });
      }
      if (await env.SUBS.get(key) === null) {
        const page = await env.SUBS.list({ prefix: "sub:", limit: MAX_SUBSCRIPTIONS });
        if (page.keys.length >= MAX_SUBSCRIPTIONS) return reply({ error: "sign-ups are full" }, 503);
      }
      await env.SUBS.put(key, JSON.stringify(sub));
      return reply({ ok: true });
    }

    const kind = { "/dog": "dog", "/storm": "storm", "/nostorm": "nostorm" }[url.pathname];
    if (kind && request.method === "POST") {
      if (request.headers.get("Origin") !== env.ALLOWED_ORIGIN) return reply({ error: "not allowed" }, 403);
      const { id, level } = await request.json().catch(() => ({}));
      if (typeof id !== "string" || !/^[a-z0-9]{8,40}$/.test(id)) return reply({ error: "bad id" }, 400);
      const phone = (await sha256("dog:" + id)).slice(0, 16);
      if (await env.SUBS.get(kind + "last:" + phone) !== null) return reply({ ok: true, repeat: true });   // one per 10 min
      const now = new Date().toISOString().slice(0, 16) + "Z";
      await env.SUBS.put(kind + "last:" + phone, "1", { expirationTtl: 600 });
      const shown = ["clear", "watch", "warning", "imminent"].includes(level) ? level : "";
      await env.SUBS.put(`${kind}:${phone}:${now}`, "", { expirationTtl: 3 * 365 * 86400, metadata: { level: shown } });
      return reply({ ok: true });
    }
    if (kind && request.method === "GET") {
      const auth = request.headers.get("Authorization") || "";
      if (!env.LIST_TOKEN || !(await sameText(auth, "Bearer " + env.LIST_TOKEN)))
        return reply({ error: "not allowed" }, 401, {});
      const notes = [];
      let cursor;
      do {
        const page = await env.SUBS.list({ prefix: kind + ":", cursor });
        for (const k of page.keys) {
          const m = k.name.match(/^[a-z]+:([^:]+):(.+)$/);
          if (m) notes.push({ phone: m[1], t: m[2], level: (k.metadata && k.metadata.level) || "" });
        }
        cursor = page.list_complete ? undefined : page.cursor;
      } while (cursor);
      return reply(notes, 200, {});
    }

    if (url.pathname === "/subscriptions") {
      const auth = request.headers.get("Authorization") || "";
      if (!env.LIST_TOKEN || !(await sameText(auth, "Bearer " + env.LIST_TOKEN)))
        return reply({ error: "not allowed" }, 401, {});
      if (request.method === "GET") {
        const subs = [];
        let cursor;
        do {
          const page = await env.SUBS.list({ prefix: "sub:", cursor });
          for (const k of page.keys) {
            const v = await env.SUBS.get(k.name);
            if (v) subs.push(JSON.parse(v));
          }
          cursor = page.list_complete ? undefined : page.cursor;
        } while (cursor);
        return reply(subs, 200, {});
      }
      if (request.method === "DELETE") {
        const { endpoint } = await request.json().catch(() => ({}));
        if (typeof endpoint !== "string") return reply({ error: "endpoint missing" }, 400, {});
        await env.SUBS.delete("sub:" + await sha256(endpoint));
        return reply({ ok: true }, 200, {});
      }
    }
    if (url.pathname.startsWith("/care/")) return care(url.pathname.slice(6), request, env, reply);
    return reply({ error: "not found" }, 404, {});
}

async function care(action, request, env, reply) {
  const kv = env.SUBS;
  const fromCheck = ["due", "claim", "release", "gone"].includes(action);
  if (fromCheck) {
    const auth = request.headers.get("Authorization") || "";
    if (!env.LIST_TOKEN || !(await sameText(auth, "Bearer " + env.LIST_TOKEN))) return reply({ error: "not allowed" }, 401, {});
    if (action === "due") return reply(await careDue(kv), 200, {});
  } else if (request.headers.get("Origin") !== env.ALLOWED_ORIGIN) return reply({ error: "not allowed" }, 403);
  if (request.method !== "POST") return reply({ error: "use POST" }, 405);

  const text = await request.text();
  if (text.length > 120000) return reply({ error: "too big" }, 413);
  let body;
  try { body = JSON.parse(text) || {}; } catch { return reply({ error: "not JSON" }, 400); }
  const { id } = body;
  if (typeof id !== "string" || !/^[0-9a-f]{64}$/.test(id)) return reply({ error: "bad id" }, 400);
  const isRef = r => typeof r === "string" && /^[0-9a-f]{16}$/.test(r);
  const phoneKey = async endpoint => `carephone:${id}:${await sha256(String(endpoint))}`;

  if (action === "claim" || action === "release") {
    if (!isRef(body.r)) return reply({ error: "bad reference" }, 400);
    const key = `caresent:${id}:${body.r}`;
    await (action === "claim" ? kv.put(key, "1", { expirationTtl: 180 * DAY }) : kv.delete(key));
    return reply({ ok: true });
  }
  if (action === "gone" || action === "leave") {
    await kv.delete(await phoneKey(body.endpoint));
    return reply({ ok: true });
  }

  const key = "care:" + id;
  const saved = await kv.get(key);
  if (action === "get") {
    if (saved === null) return reply({ error: "no such family" }, 404);
    const family = JSON.parse(saved);
    if (Date.now() - family.at > 30 * DAY * 1000) await putFamily(kv, key, family);       // still in use: keep it
    return reply({ data: family.data });
  }
  if (action === "save") {
    const { data, reminders } = body;
    if (typeof data !== "string" || data.length > 60000 || !/^[\w-]+$/.test(data)) return reply({ error: "bad data" }, 400);
    if (!Array.isArray(reminders) || reminders.length > 40 || !reminders.every(r => r && Number.isSafeInteger(r.t) && r.t > 0 &&
        isRef(r.r) && typeof r.x === "string" && /^[\w-]{1,2000}$/.test(r.x))) return reply({ error: "bad reminders" }, 400);
    if (saved === null) {
      const page = await kv.list({ prefix: "care:", limit: MAX_FAMILIES });
      if (page.keys.length >= MAX_FAMILIES) return reply({ error: "pet care is full" }, 503);
    }
    await putFamily(kv, key, { data, reminders: reminders.map(({ t, r, x }) => ({ t, r, x })) });
    return reply({ ok: true });
  }
  if (action === "phone") {
    const sub = await readSubscription({ text: async () => JSON.stringify(body.sub || null) });
    if (!sub) return reply({ error: "not a push subscription" }, 400);
    if (saved === null) return reply({ error: "no such family" }, 404);
    const mine = await phoneKey(sub.endpoint);
    const page = await kv.list({ prefix: `carephone:${id}:` });
    if (page.keys.length >= MAX_FAMILY_PHONES && !page.keys.some(k => k.name === mine))
      return reply({ error: "this family already has " + MAX_FAMILY_PHONES + " phones" }, 503);
    await kv.put(mine, JSON.stringify(sub), { expirationTtl: FAMILY_TTL });
    return reply({ ok: true });
  }
  return reply({ error: "not found" }, 404);
}

// The reminder times (in minutes) also go in the key's metadata, so looking for due ones takes a single list call.
async function putFamily(kv, key, family) {
  await kv.put(key, JSON.stringify({ ...family, at: Date.now() }), { expirationTtl: FAMILY_TTL,
    metadata: { t: family.reminders.map(r => Math.floor(r.t / 60000)) } });
}

async function careDue(kv) {
  const now = Date.now(), isDue = t => t <= now && t > now - SEND_WITHIN;
  const out = [];
  let cursor;
  do {
    const page = await kv.list({ prefix: "care:", cursor });
    for (const k of page.keys) {
      if (!((k.metadata && k.metadata.t) || []).some(t => isDue(t * 60000))) continue;
      const id = k.name.slice(5), family = JSON.parse(await kv.get(k.name) || "null");
      const due = [];
      for (const r of (family ? family.reminders : []))
        if (isDue(r.t) && await kv.get(`caresent:${id}:${r.r}`) === null) due.push({ r: r.r, x: r.x });
      if (!due.length) continue;
      const phones = [];
      for (const p of (await kv.list({ prefix: `carephone:${id}:` })).keys) {
        const sub = await kv.get(p.name);
        if (sub) phones.push(JSON.parse(sub));
      }
      if (phones.length) out.push({ id, due, phones });
    }
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return out;
}

async function readSubscription(request) {
  const text = await request.text();
  if (text.length > 4000) return null;
  let s;
  try { s = JSON.parse(text); } catch { return null; }
  if (!s || typeof s.endpoint !== "string" || !s.keys) return null;
  let host;
  try {
    const u = new URL(s.endpoint);
    if (u.protocol !== "https:") return null;
    host = u.hostname;
  } catch { return null; }
  if (!PUSH_HOSTS.some(re => re.test(host))) return null;
  const { p256dh, auth } = s.keys;
  if (typeof p256dh !== "string" || typeof auth !== "string" || p256dh.length > 200 || auth.length > 100) return null;
  return { endpoint: s.endpoint, keys: { p256dh, auth } };
}

async function sha256(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

async function sameText(a, b) {        // compare hashes, so timing says nothing about the token
  return (await sha256(a)) === (await sha256(b));
}
