// Pet care card: medication, food and baths, shared by a family through a private link.
// The list lives on the phone and, encrypted, in the sign-up service. Sums and encryption are in care-core.js;
// say(), $, ES, isIOS and isStandalone come from index.html.
(() => {
  const C = CareCore, PREFS = "stormwatch-prefs";
  const today = () => C.dayOf(new Date());
  let family = null;              // { code, doc }
  let view = { name: "list" };    // or form, setup, join, share
  let invite = null;              // a code from the link that opened the page
  let problem = "", note = "", hasPush = null;     // null: not checked yet

  // ---- Small helpers. Names are typed by people, so text always goes in as text, never as HTML.
  function el(tag, props = {}, ...children) {
    const e = Object.assign(document.createElement(tag), props);
    e.append(...children.filter(c => c != null && c !== false));
    return e;
  }
  const button = (text, onclick, className = "") => el("button", { type: "button", textContent: text, onclick, className });
  const muted = text => el("div", { className: "muted", textContent: text });
  const amount = x => (Math.round(x * 100) / 100).toLocaleString(ES ? "es-UY" : "en", { maximumFractionDigits: 2 });
  const plain = x => String(Math.round(x * 1000) / 1000).replace(".", ES ? "," : ".");       // for input boxes
  const items = () => family.doc.items.filter(i => !i.del);
  const petName = () => family.doc.pet.name;

  // ---- Storage and syncing.
  function remember() {
    localStorage.setItem("care", JSON.stringify(family));
    if ("caches" in window) caches.open(PREFS).then(c => c.put("family", new Response(family.code))).catch(() => {});
  }
  function forget() {
    family = null;
    localStorage.removeItem("care"); localStorage.removeItem("carePhone");
    if ("caches" in window) caches.open(PREFS).then(c => c.delete("family")).catch(() => {});
  }
  async function call(action, body) {
    const r = await fetch(window.SIGNUP_URL.replace(/\/$/, "") + "/care/" + action, { method: "POST",
      headers: { "Content-Type": "text/plain" }, body: JSON.stringify(body), cache: "no-store" });
    const answer = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(answer.error || r.status), { status: r.status });
    return answer;
  }
  async function fetchDoc(code) {
    return C.open(code, (await call("get", { id: await C.familyId(code) })).data);
  }

  let syncing = null, again = false, timer = null;
  function sync() {
    if (syncing) { again = true; return syncing; }
    syncing = syncOnce().finally(() => { syncing = null; if (again) { again = false; sync(); } });
    return syncing;
  }
  async function syncOnce() {
    if (!family) return;
    const { code } = family;
    clearTimeout(timer);
    try {
      let remote = null;
      try { remote = await fetchDoc(code); } catch (e) { if (e.status !== 404) throw e; }
      if (!family || family.code !== code) return;
      const merged = remote ? C.merge(family.doc, remote) : family.doc;
      const changed = !C.same(merged, family.doc);
      family.doc = merged;
      if (changed) remember();
      if (!remote || !C.same(merged, remote))
        await call("save", { id: await C.familyId(code), data: await C.seal(code, merged),
                             reminders: await C.sealedReminders(code, merged, new Date()) });
      problem = "";
      await registerPhone();
    } catch (e) {
      problem = say("Saved on this phone, but not shared yet. Trying again soon. (", "Guardado en este teléfono, pero todavía sin compartir. Se reintenta pronto. (") + e.message + ")";
      timer = setTimeout(sync, 20000);
    }
    if (view.name === "list") draw();          // never redraw a form someone is filling in
  }
  function put(item) {
    family.doc = { ...family.doc, items: [...family.doc.items.filter(i => i.id !== item.id), item] };
    remember(); sync();
  }

  // Reminders go to every family phone that has alerts on.
  async function registerPhone() {
    const reg = "serviceWorker" in navigator && await navigator.serviceWorker.getRegistration();
    const sub = reg && reg.pushManager && await reg.pushManager.getSubscription();
    hasPush = !!sub;
    if (!sub || !family) return;
    const mark = family.code + " " + sub.endpoint, monthAgo = Date.now() - 30 * 86400000;
    let done = {};
    try { done = JSON.parse(localStorage.getItem("carePhone")) || {}; } catch {}
    if (done.mark === mark && done.at > monthAgo) return;
    await call("phone", { id: await C.familyId(family.code), sub: sub.toJSON() });
    localStorage.setItem("carePhone", JSON.stringify({ mark, at: Date.now() }));
  }
  async function leave() {         // stop this phone's reminders for the current list
    let done;
    try { done = JSON.parse(localStorage.getItem("carePhone")); } catch {}
    if (done) await call("leave", { id: await C.familyId(family.code), endpoint: done.mark.split(" ")[1] });
    localStorage.removeItem("carePhone");
  }
  window.carePhoneReady = () => registerPhone().catch(() => {}).then(() => { if (view.name === "list") draw(); });

  // ---- The card.
  function show(name, more = {}) { view = { name, ...more }; draw(); scrollTo(0, 0); }
  function draw() {
    if (!window.SIGNUP_URL) return;
    $("care").hidden = false;
    $("care-title").textContent = family && petName() ? say(`${petName()}'s care`, `Cuidados de ${petName()}`)
                                                      : say("Pet care", "Cuidados de tu mascota");
    const screen = invite ? drawInvite : view.name !== "list" ? { form: drawForm, setup: drawSetup, join: drawJoin, share: drawShare }[view.name]
                 : family ? drawList : drawIntro;
    const due = family ? items().filter(i => urgency(i) <= 0).length : 0;
    $("tab-due").hidden = !due; $("tab-due").textContent = due;
    $("tab-due").setAttribute("aria-label", say(`${due} due`, `${due} pendientes`));
    $("care-body").replaceChildren(...[screen()].flat().filter(Boolean));
  }

  function drawIntro() {
    return [el("div", { textContent: say("Never run out of medication or food. Add what your pet takes, and Stormwatch tells you when to buy more and when a bath is due.",
                                         "Que no falten la medicación ni la comida. Agregá lo que toma tu mascota y Stormwatch te avisa cuándo comprar más y cuándo toca baño.") }),
      button(say("Set up", "Empezar"), () => show("setup")),
      button(say("I have a family link", "Tengo un enlace familiar"), () => show("join"), "secondary")];
  }

  function drawSetup() {
    const name = el("input", { maxLength: 40, autocomplete: "off", value: family ? petName() : "" });
    const error = el("div", { className: "err" });
    return el("form", { className: "care-form", onsubmit: e => {
      e.preventDefault();
      if (!name.value.trim()) { error.textContent = say("Write a name.", "Escribí un nombre."); name.focus(); return; }
      const pet = { name: name.value.trim(), u: Date.now() };
      family = family ? { ...family, doc: { ...family.doc, pet } } : { code: C.newCode(), doc: { v: 1, pet, items: [] } };
      note = ""; remember(); sync(); show("list");
    } }, label(say("What's your pet's name?", "¿Cómo se llama tu mascota?"), name), error,
      el("div", {}, submit(say("Save", "Guardar")), cancel()));
  }
  const submit = text => el("button", { type: "submit", textContent: text });
  const cancel = () => button(say("Cancel", "Cancelar"), () => show("list"), "secondary");
  const label = (text, input, hint) => el("label", {}, text, input, hint && muted(hint));

  function supplyLine(i, s) {
    if (i.type === "food") return say(`${amount(i.grams)} g a day · about ${amount(s.left)} kg left`, `${amount(i.grams)} g por día · quedan unos ${amount(s.left)} kg`);
    const unit = { tablet: [say("tablets", "comprimidos"), say("tablets", "comprimidos")], ml: ["ml", "ml"], drops: [say("drops", "gotas"), "ml"] }[i.unit];
    const even = i.doses.every(d => d === i.doses[0]), n = i.doses.length;
    const one = i.unit === "tablet" && i.doses[0] <= 1 ? say("tablet", "comprimido") : unit[0];
    const dose = !even ? `${i.doses.map(amount).join(" + ")} ${unit[0]} ${say("a day", "por día")}`
      : `${amount(i.doses[0])} ${one}, ${n === 1 ? say("once a day", "una vez por día") : say(`${n} times a day`, `${n} veces por día`)}`;
    return dose + " · " + say(`about ${amount(s.left)} ${unit[1]} left`, `quedan unos ${amount(s.left)} ${unit[1]}`);
  }

  function drawItem(i) {
    const t = today(), name = i.type === "bath" ? say("Bath", "Baño") : [i.name, i.strength].filter(Boolean).join(" ");
    const color = days => days <= 2 ? "var(--imminent)" : "var(--watch)";
    let state, tone, line, action;
    if (i.type === "bath") {
      const b = C.bath(i, t);
      state = b.days < 0 ? say(`${-b.days} day${b.days === -1 ? "" : "s"} late`, `${-b.days} día${b.days === -1 ? "" : "s"} de atraso`)
        : b.days === 0 ? say("Due today", "Toca hoy") : b.days === 1 ? say("Due tomorrow", "Toca mañana") : say(`In ${b.days} days`, `En ${b.days} días`);
      tone = b.days <= 0 ? "var(--watch)" : "";
      line = say(`Every ${i.every} days · next ${C.longDay(b.due, false)}`, `Cada ${i.every} días · próximo ${C.longDay(b.due, true)}`);
      action = button(say("Done today", "Hecho hoy"), () => {
        note = say("Noted. The next bath is counted from today.", "Anotado. El próximo baño se cuenta desde hoy.");
        put({ ...i, last: t, u: Date.now() }); draw();
      });
      if (i.last === t) action.disabled = true, action.className = "secondary";
    } else {
      const s = C.supply(i, t), enough = C.addDays(s.runsOut, -1);
      state = s.days <= 0 ? say("Out", "Se terminó") : s.days <= i.lead ? say(`Buy now: ${s.days} day${s.days === 1 ? "" : "s"} left`, `Comprar: queda${s.days === 1 ? "" : "n"} ${s.days} día${s.days === 1 ? "" : "s"}`)
        : say(`${s.days} days left`, `Quedan ${s.days} días`);
      tone = s.days <= i.lead ? color(s.days) : "";
      line = supplyLine(i, s) + (s.days > 0 ? " · " + say(`enough until ${C.longDay(enough, false)}`, `alcanza hasta el ${C.longDay(enough, true)}`) : "");
      action = button(say("Bought more", "Compré más"), () => {
        const next = C.bought(i, t, Date.now()), unit = i.type === "food" ? "kg" : i.unit === "tablet" ? say("tablets", "comprimidos") : "ml";
        note = say(`Added ${amount(i.pack)} ${unit} of ${i.name}. You now have about ${amount(next.left)}. If that's off, tap Edit.`,
                   `Se sumaron ${amount(i.pack)} ${unit} de ${i.name}. Ahora hay unos ${amount(next.left)}. Si no coincide, tocá Editar.`);
        put(next); draw();
      });
    }
    const stateEl = el("span", { className: "care-state", textContent: state });
    if (tone) stateEl.style.setProperty("--state", tone);
    const icon = { med: "💊", food: "🥣", bath: "🛁" }[i.type];
    return el("div", { className: "care-item" }, el("div", { className: "care-head" }, el("b", { textContent: `${icon} ${name}` }), stateEl),
      muted(line), action, button(say("Edit", "Editar"), () => { note = ""; show("form", { type: i.type, item: i }); }, "secondary"));
  }

  // Days until it needs attention: 0 or less means buy it, or bath time.
  const urgency = i => i.type === "bath" ? C.bath(i, today()).days : C.supply(i, today()).days - i.lead;
  function drawList() {
    const list = items().sort((a, b) => urgency(a) - urgency(b));             // most urgent first
    const add = (type, text) => button(text, () => { note = ""; show("form", { type }); }, "secondary");
    return [
      note && el("div", { textContent: note, role: "status" }),
      ...(list.length ? list.map(drawItem) : [el("div", { textContent: say("Now add what they take, eat and need.", "Ahora agregá lo que toma, lo que come y sus baños.") })]),
      el("div", { className: "care-more" }, add("med", say("+ Medication", "+ Medicación")), add("food", say("+ Food", "+ Comida")), add("bath", say("+ Bath", "+ Baño"))),
      hasPush === false && el("div", { className: "err", textContent: say("This phone won't get reminders yet. Turn on alerts at the top of the page.",
        "Este teléfono todavía no recibe recordatorios. Activá las alertas arriba en la página.") }),
      problem && el("div", { className: "err", textContent: problem }),
      el("div", {}, button(say("Share with family", "Compartir con la familia"), () => show("share"), "link"),
        button(say("Change name", "Cambiar nombre"), () => show("setup"), "link")),
    ];
  }

  // ---- Add or edit one thing.
  function drawForm() {
    const { type } = view, old = view.item;
    const error = el("div", { className: "err", role: "alert" });
    const text = (value = "") => el("input", { value, maxLength: 60, autocomplete: "off" });
    const number = value => el("input", { value: value == null ? "" : plain(value), inputMode: "decimal", autocomplete: "off", maxLength: 12 });
    const pick = (value, options) => {
      const s = el("select", {}, ...options.map(([v, t]) => el("option", { value: v, textContent: t })));
      s.value = value; return s;
    };
    const read = (input, what, { min = 0, whole = false, zero = false, max = 100000 } = {}) => {
      const n = C.parseNumber(input.value);
      if (!(n <= max) || n < min || (n === 0 && !zero) || (whole && !Number.isInteger(n))) {
        input.focus();
        throw new Error(say(`Check "${what}"`, `Revisá "${what}"`) + (min ? say(`: ${min} or more.`, `: ${min} o más.`) : "."));
      }
      return n;
    };
    const readName = (input, what) => {
      if (!input.value.trim()) { input.focus(); throw new Error(say(`Fill in "${what}".`, `Completá "${what}".`)); }
      return input.value.trim();
    };
    const T = { name: say("Name", "Nombre"), left: say("How much is left now", "Cuánto queda ahora"), lead: say("Remind me this many days before it runs out", "Avisarme cuántos días antes de que se termine") };
    const leadHint = say("You'll get one more reminder 2 days before.", "Llega otro aviso 2 días antes.");
    const s = old && type !== "bath" && C.supply(old, today());
    let fields, collect;

    if (type === "med") {
      const name = text(old && old.name), strength = text(old && old.strength);
      const unit = pick(old ? old.unit : "tablet", [["tablet", say("Tablets or capsules", "Comprimidos o cápsulas")], ["ml", say("Liquid, measured in ml", "Líquido, medido en ml")], ["drops", say("Drops", "Gotas")]]);
      const times = pick(old ? old.doses.length : 2, [1, 2, 3, 4].map(n => [n, String(n)]));
      const boxes = [0, 1, 2, 3].map(k => number(old && old.doses[k]));
      boxes.forEach((b, k) => b.setAttribute("aria-label", say(`Dose ${k + 1}`, `Toma ${k + 1}`)));
      const perMl = number(old && old.dropsPerMl || 20), pack = number(old && old.pack), left = number(s && s.left), lead = number(old ? old.lead : 7);
      const doseText = el("span"), packText = el("span"), leftText = el("span");
      const perMlRow = label(say("Drops in 1 ml", "Gotas en 1 ml"), perMl, say("It's on the leaflet. 20 is the usual number.", "Está en el prospecto. Lo habitual es 20."));
      const update = () => {
        boxes.forEach((b, k) => { b.hidden = k >= times.value; });
        perMlRow.hidden = unit.value !== "drops";
        const u = { tablet: say("tablets", "comprimidos"), ml: "ml", drops: say("drops", "gotas") }[unit.value], stock = unit.value === "tablet" ? u : "ml";
        doseText.textContent = say(`Each dose, in ${u}`, `Cada toma, en ${u}`);
        packText.textContent = unit.value === "tablet" ? say("Tablets in a box", "Comprimidos por caja") : say("Size of the bottle, in ml", "Tamaño del frasco, en ml");
        leftText.textContent = `${T.left}, ${say("in", "en")} ${stock}`;
      };
      unit.onchange = times.onchange = update;
      // The usual case is the same dose every time: copy the first one into boxes nobody has touched.
      boxes.forEach((b, k) => b.addEventListener("input", () => { if (k) b.touched = true; else boxes.slice(1).forEach(o => { if (!o.touched && !old) o.value = b.value; }); }));
      update();
      fields = [label(T.name, name), label(say("Strength (optional)", "Concentración (opcional)"), strength, say("For example: 100 mg", "Por ejemplo: 100 mg")),
        label(say("Presentation", "Presentación"), unit), label(say("Times a day", "Veces por día"), times),
        el("div", {}, el("label", {}, doseText), el("div", { className: "doses" }, ...boxes), muted(say("Halves are fine: 0.5 or 1/2.", "Puede ser medio: 0,5 o 1/2."))),
        perMlRow, el("label", {}, packText, pack), el("label", {}, leftText, left, muted(say("Count today's doses that are still to come.", "Contá también las tomas de hoy que faltan."))), label(T.lead, lead, leadHint)];
      collect = () => ({ name: readName(name, T.name), strength: strength.value.trim(), unit: unit.value,
        doses: boxes.slice(0, times.value).map((b, k) => read(b, say(`Dose ${k + 1}`, `Toma ${k + 1}`))),
        ...(unit.value === "drops" && { dropsPerMl: read(perMl, say("Drops in 1 ml", "Gotas en 1 ml")) }),
        pack: read(pack, packText.textContent), left: read(left, leftText.textContent, { zero: true }), at: today(),
        lead: read(lead, T.lead, { min: 3, max: 90, whole: true }) });
    } else if (type === "food") {
      const name = text(old ? old.name : ""), grams = number(old && old.grams), pack = number(old && old.pack), left = number(s && s.left), lead = number(old ? old.lead : 7);
      const G = say("Grams a day, in total", "Gramos por día, en total"), P = say("Size of the bag, in kg", "Tamaño de la bolsa, en kg"), L = T.left + ", " + say("in", "en") + " kg";
      fields = [label(T.name, name), label(G, grams), label(P, pack), label(L, left, say("A guess is fine.", "Puede ser aproximado.")), label(T.lead, lead, leadHint)];
      collect = () => ({ name: readName(name, T.name), grams: read(grams, G), pack: read(pack, P, { max: 200 }), left: read(left, L, { zero: true, max: 1000 }),
        at: today(), lead: read(lead, T.lead, { min: 3, max: 90, whole: true }) });
    } else {
      const every = number(old ? old.every : 30), last = el("input", { type: "date", value: old ? old.last : today(), max: today() });
      const E = say("Days between baths", "Días entre baños"), D = say("Last bath", "Último baño");
      fields = [label(E, every), label(D, last)];
      collect = () => {
        const n = read(every, E, { min: 1, max: 365, whole: true });
        if (!last.value || last.value > today()) { last.focus(); throw new Error(say(`Check "${D}".`, `Revisá "${D}".`)); }
        return { every: n, last: last.value };
      };
    }

    const remove = old && button(say("Remove", "Quitar"), () => {
      if (!remove.sure) { remove.sure = true; remove.textContent = say("Tap again to remove", "Tocá otra vez para quitar"); return; }
      put({ id: old.id, del: true, u: Date.now() }); show("list");
    }, "link");
    return el("form", { className: "care-form", noValidate: true, onsubmit: e => {
      e.preventDefault();
      let item;
      try { item = collect(); } catch (x) { error.textContent = x.message; return; }
      put({ id: old ? old.id : C.newCode().slice(0, 12), type, ...item, u: Date.now() });
      note = ""; show("list");
    } }, ...fields, error, el("div", {}, submit(say("Save", "Guardar")), cancel()), remove);
  }

  // ---- Sharing.
  const linkFor = code => location.origin + location.pathname + "#family=" + code;
  function copyButton(link) {
    const b = button(say("Copy link", "Copiar enlace"), async () => {
      try { await navigator.clipboard.writeText(link); b.textContent = say("Copied", "Copiado"); }
      catch { box.select(); }
    }, "secondary");
    const box = el("textarea", { readOnly: true, value: link });
    return [box, b];
  }
  function drawShare() {
    const link = linkFor(family.code), title = say(`${petName()}'s care on Stormwatch`, `Cuidados de ${petName()} en Stormwatch`);
    return [el("div", { textContent: say(`Anyone with this link can see and change ${petName()}'s list, so send it only to family.`,
        `Quien tenga este enlace puede ver y cambiar la lista de ${petName()}. Mandalo solo a tu familia.`) }),
      ...(navigator.share ? [button(say("Send link", "Enviar enlace"), () => navigator.share({ title, url: link }).catch(() => {}))] : []),
      ...copyButton(link),
      muted(say("Keep a copy yourself: it also brings the list back if you lose this phone. On an iPhone, they install Stormwatch, tap \"I have a family link\" there and paste it.",
        "Guardate una copia: también sirve para recuperar la lista si perdés este teléfono. En un iPhone, hay que instalar Stormwatch, tocar \"Tengo un enlace familiar\" ahí y pegarlo.")),
      button(say("Back", "Volver"), () => show("list"), "secondary"), leaveButton()];
  }
  function leaveButton() {
    const b = button(say("Remove the list from this phone", "Quitar la lista de este teléfono"), async () => {
      if (!b.sure) { b.sure = true; b.textContent = say("Tap again. You'll need the link to get it back.", "Tocá otra vez. Vas a necesitar el enlace para recuperarla."); return; }
      try {
        await sync();
        if (problem) throw new Error();
        await leave();
      } catch { b.sure = false; b.textContent = say("No connection. Try again later.", "Sin conexión. Probá más tarde."); return; }
      forget(); show("list");
    }, "link");
    return el("div", {}, b);
  }

  async function join(code, error, b) {
    b.disabled = true;
    try {
      const doc = await fetchDoc(code);
      if (family && family.code !== code) await leave().catch(() => {});
      family = { code, doc: family && family.code === code ? C.merge(family.doc, doc) : doc };
      invite = null; note = ""; remember(); show("list"); sync();
    } catch (e) {
      b.disabled = false;
      error.textContent = e.status === 404 ? say("That link doesn't open any list. Ask for a new one.", "Ese enlace no abre ninguna lista. Pedí uno nuevo.")
        : say("Could not open the list: ", "No se pudo abrir la lista: ") + e.message;
    }
  }
  function drawJoin() {
    const box = el("input", { autocomplete: "off", autocapitalize: "off", spellcheck: false }), error = el("div", { className: "err", role: "alert" });
    const go = submit(say("Open the list", "Abrir la lista"));
    return el("form", { className: "care-form", onsubmit: e => {
      e.preventDefault();
      const code = C.findCode(box.value);
      if (!code) { error.textContent = say("Paste the whole link you were sent.", "Pegá el enlace completo que te mandaron."); return; }
      join(code, error, go);
    } }, label(say("Paste the family link", "Pegá el enlace familiar"), box), error, el("div", {}, go, cancel()));
  }
  // The page was opened from a family link. On iPhone, the Home Screen app can't see what Safari saved, so it has to be pasted there.
  function drawInvite() {
    const error = el("div", { className: "err", role: "alert" }), other = family && family.code !== invite;
    const open = button(say("Open the list here", "Abrir la lista acá"), () => join(invite, error, open));
    const no = button(say("Not now", "Ahora no"), () => { invite = null; show("list"); }, "secondary");
    const text = isIOS && !isStandalone
      ? say("You've been sent a pet care list. To get its reminders: copy this link, install Stormwatch as shown above, open it from the Home Screen, tap \"I have a family link\" and paste it.",
            "Te mandaron una lista de cuidados. Para recibir los recordatorios: copiá este enlace, instalá Stormwatch como se explica arriba, abrilo desde la pantalla de inicio, tocá \"Tengo un enlace familiar\" y pegalo.")
      : say("You've been sent a pet care list.", "Te mandaron una lista de cuidados.");
    return [el("div", { textContent: text }), ...(isIOS && !isStandalone ? copyButton(linkFor(invite)) : []),
      other && el("div", { className: "err", textContent: say(`It replaces ${petName()}'s list on this phone. Keep that list's link first if you want it back.`,
        `Reemplaza la lista de ${petName()} en este teléfono. Guardá antes su enlace si querés recuperarla.`) }), open, no, error];
  }

  function readInvite() {
    if (location.hash === "#care") { history.replaceState(null, "", location.pathname + location.search); showTab("care"); }
    const code = C.findCode(location.hash);
    if (!code) return;
    history.replaceState(null, "", location.pathname + location.search);
    if (!family || family.code !== code) invite = code;
    showTab("care");
  }

  try { family = JSON.parse(localStorage.getItem("care")); } catch {}
  readInvite();
  addEventListener("hashchange", () => { readInvite(); draw(); });
  draw();
  if (family) { remember(); sync(); }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { if (view.name === "list") draw(); sync(); } });
})();
