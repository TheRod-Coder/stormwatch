import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

process.env.TZ = "America/Montevideo";
const root = new URL("..", import.meta.url);
(0, eval)(readFileSync(new URL("site/care-core.js", root), "utf8"));
const C = globalThis.CareCore;
const copy = join(mkdtempSync(join(tmpdir(), "worker-")), "worker.mjs");
writeFileSync(copy, readFileSync(new URL("signup/worker.js", root)));
const worker = (await import(pathToFileURL(copy))).default;

const med = { id: "m", u: 1, type: "med", name: "Pheno", strength: "100 mg", unit: "tablet", doses: [1, 1.5], pack: 30, left: 25, at: "2026-12-22", lead: 7 };
const doc = items => ({ v: 1, pet: { name: "Toby", u: 1 }, items });

test("numbers people type", () => {
  for (const [t, n] of [["1.5", 1.5], ["1,5", 1.5], ["1/2", .5], ["½", .5], ["1½", 1.5], ["1 1/2", 1.5], [" 2 ", 2], ["0", 0]])
    assert.equal(C.parseNumber(t), n, t);
  for (const t of ["", "abc", "-1", "1/0", "1.2.3", "2 tabs"]) assert.ok(Number.isNaN(C.parseNumber(t)), t);
});

test("run-out dates", () => {
  let s = C.supply(med, "2026-12-22");                    // 2.5 a day, 25 left: exactly 10 days
  assert.deepEqual([s.runsOut, s.days, s.left, s.buyOn], ["2027-01-01", 10, 25, "2026-12-25"]);
  s = C.supply(med, "2026-12-26");
  assert.deepEqual([s.runsOut, s.days, s.left], ["2027-01-01", 6, 15]);
  assert.equal(C.supply(med, "2027-02-01").left, 0);
  assert.equal(C.supply({ ...med, doses: [.1, .2], left: .9 }, "2026-12-22").days, 3);      // rounding
  assert.equal(C.supply({ ...med, unit: "drops", dropsPerMl: 20, doses: [10, 10], left: 30 }, "2026-12-22").days, 30);
  assert.equal(C.supply({ ...med, type: "food", grams: 300, left: 3 }, "2026-12-22").days, 10);
  const b = C.bought(med, "2026-12-26", 5);
  assert.deepEqual([b.left, b.at, b.u], [45, "2026-12-26", 5]);
});

test("merging keeps the newest edit of each item, and deletions", () => {
  const a = doc([{ ...med, u: 5, left: 1 }, { id: "x", u: 1, type: "bath" }]);
  const b = doc([{ ...med, u: 3 }, { id: "x", u: 2, del: true }, { id: "y", u: 1, type: "bath" }]);
  const m = C.merge(a, b);
  assert.deepEqual(m.items.map(i => [i.id, i.u]), [["m", 5], ["x", 2], ["y", 1]]);
  assert.ok(C.same(m, C.merge(b, a)));
  assert.ok(C.same(m, C.merge(m, a)));
});

test("reminder plan", () => {
  const now = new Date(2026, 11, 22, 17), plan = d => C.planReminders(d, now).map(r => [r.kind, C.dayOf(r.t), r.t.getHours()]);
  const bath = { id: "b", u: 1, type: "bath", name: "Bath", every: 10, last: "2026-12-20" };
  assert.deepEqual(plan(doc([med, bath])), [["buy", "2026-12-25", 9], ["last", "2026-12-30", 9], ["bath", "2026-12-30", 9]]);
  assert.deepEqual(plan(doc([{ ...med, left: 10 }])), [["buy", "2026-12-23", 9], ["last", "2026-12-24", 9]]);   // late: next morning
  assert.deepEqual(plan(doc([{ ...med, left: 0 }, { ...bath, del: true }])), []);
});

test("encryption", async () => {
  const code = C.newCode(), text = await C.seal(code, { a: "ñ" });
  assert.equal(code.length, 32);
  assert.deepEqual(await C.open(code, text), { a: "ñ" });
  await assert.rejects(C.open(C.newCode(), text));
  assert.equal(C.findCode("mirá https://x.io/s/#family=" + code + " !"), code);
  assert.equal(C.findCode(code), code);
  assert.equal(C.findCode("https://x.io/s/"), null);
});

class KV {
  m = new Map();
  async get(k) { return this.m.has(k) ? this.m.get(k).v : null; }
  async put(k, v, o = {}) { assert.ok(JSON.stringify(o.metadata || {}).length <= 1024); this.m.set(k, { v, metadata: o.metadata }); }
  async delete(k) { this.m.delete(k); }
  async list({ prefix, limit = 1000 }) {
    return { keys: [...this.m].filter(([k]) => k.startsWith(prefix)).slice(0, limit).map(([name, { metadata }]) => ({ name, metadata })), list_complete: true };
  }
}
const ORIGIN = "https://therod-coder.github.io";
const sub = n => ({ endpoint: "https://web.push.apple.com/" + n, keys: { p256dh: "a", auth: "b" } });

test("service: save, share, due, claim, release, gone", async () => {
  const env = { SUBS: new KV(), ALLOWED_ORIGIN: ORIGIN, LIST_TOKEN: "secret" };
  const ask = async (path, body, headers = { Origin: ORIGIN }) => {
    const r = await worker.fetch(new Request("https://s.dev/care/" + path, body ? { method: "POST", body: JSON.stringify(body), headers } : { headers }), env);
    return { status: r.status, ...(await r.json().then(j => ({ json: j }))) };
  };
  const token = { Authorization: "Bearer secret" };
  const code = C.newCode(), id = await C.familyId(code), d = doc([med]);
  assert.equal((await ask("get", { id })).status, 404);
  assert.equal((await ask("phone", { id, sub: sub(1) })).status, 404);
  const reminders = await C.sealedReminders(code, d, new Date(2026, 11, 22, 17));
  assert.equal((await ask("save", { id, data: await C.seal(code, d), reminders })).status, 200);
  assert.deepEqual(await C.open(code, (await ask("get", { id })).json.data), d);
  assert.ok(![...env.SUBS.m.values()].some(x => /Pheno|Toby/.test(x.v)));          // nothing readable is stored

  assert.equal((await ask("get", { id }, { Origin: "https://evil.example" })).status, 403);
  assert.equal((await ask("due")).status, 401);
  assert.equal((await ask("claim", { id, r: reminders[0].r })).status, 401);
  assert.equal((await ask("save", { id, data: "a b", reminders: [] })).status, 400);
  assert.equal((await ask("phone", { id, sub: { ...sub(1), endpoint: "https://evil.example/" } })).status, 400);

  // Make the first reminder due now, the second too old, a third in the future.
  const at = [Date.now() - 60000, Date.now() - 4 * 86400000, Date.now() + 3600000];
  const three = [...reminders, { ...reminders[0], r: "0123456789abcdef" }].map((r, i) => ({ ...r, t: at[i] }));
  await ask("save", { id, data: await C.seal(code, d), reminders: three });
  assert.deepEqual((await ask("due", null, token)).json, []);                       // no phones yet
  await ask("phone", { id, sub: sub(1) }); await ask("phone", { id, sub: sub(2) });
  let due = (await ask("due", null, token)).json;
  assert.deepEqual([due.length, due[0].due.length, due[0].phones.length], [1, 1, 2]);
  assert.match((await C.open(code, due[0].due[0].x)).en.title, /Buy Pheno/);
  await ask("claim", { id, r: due[0].due[0].r }, token);
  assert.deepEqual((await ask("due", null, token)).json, []);
  await ask("release", { id, r: due[0].due[0].r }, token);
  await ask("gone", { id, endpoint: sub(1).endpoint }, token);
  due = (await ask("due", null, token)).json;
  assert.deepEqual(due[0].phones.map(p => p.endpoint), [sub(2).endpoint]);
  // Storm sign-ups must never pick up pet care records.
  const subs = await worker.fetch(new Request("https://s.dev/subscriptions", { headers: token }), env);
  assert.deepEqual(await subs.json(), []);
});

test("40 reminders fit in the metadata limit", async () => {
  const env = { SUBS: new KV(), ALLOWED_ORIGIN: ORIGIN }, code = C.newCode();
  const reminders = await C.sealedReminders(code, doc(Array.from({ length: 30 }, (_, i) => ({ ...med, id: "m" + i }))), new Date(2026, 11, 22));
  assert.equal(reminders.length, 40);
  const r = await worker.fetch(new Request("https://s.dev/care/save", { method: "POST", headers: { Origin: ORIGIN },
    body: JSON.stringify({ id: await C.familyId(code), data: "abc", reminders }) }), env);
  assert.equal(r.status, 200);
});

test("alert worker opens reminders, and always shows something", async () => {
  const on = {}, shown = [], prefs = {};
  const self = { addEventListener: (k, f) => { on[k] = f; }, navigator: { language: "en-US" }, CareCore: C,
    registration: { showNotification: async (title, o) => shown.push([title, o.body, o.tag]) } };
  const caches = { open: async () => ({ match: async k => prefs[k] && new Response(prefs[k]) }) };
  new Function("self", "caches", "importScripts", "CareCore", readFileSync(new URL("site/sw.js", root), "utf8"))(self, caches, () => {}, C);
  const push = async m => { let work; on.push({ data: { json: () => m }, waitUntil: p => { work = p; } }); await work; };
  const code = C.newCode(), care = await C.seal(code, { en: { title: "Buy X", body: "b" }, es: { title: "Comprar X", body: "b" } });
  const m = { title: "Reminder", body: "o", title_es: "Recordatorio", body_es: "o", care, ref: "r" };
  await push(m);                                                  // no family code on this phone
  prefs.family = code; await push(m);
  prefs.lang = "es"; await push(m);
  prefs.family = C.newCode(); await push(m);                      // another family's code
  await push({ title: "Storm", body: "o", title_es: "Tormenta", body_es: "o" });
  assert.deepEqual(shown.map(s => s[0]), ["Reminder", "Buy X", "Comprar X", "Recordatorio", "Tormenta"]);
  assert.deepEqual(shown.slice(0, 4).map(s => s[2]), ["care-r", "care-r", "care-r", "care-r"]);
  assert.match(shown[4][2], /^storm-\d+$/);             // each storm alert has its own tag
});
