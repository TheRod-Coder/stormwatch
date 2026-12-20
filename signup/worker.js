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

const PUSH_HOSTS = [/(^|\.)push\.apple\.com$/, /^fcm\.googleapis\.com$/, /^android\.googleapis\.com$/,
  /(^|\.)push\.services\.mozilla\.com$/, /(^|\.)notify\.windows\.com$/];
const MAX_SUBSCRIPTIONS = 1000;   // also the most one KV list call returns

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
    return reply({ error: "not found" }, 404, {});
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
