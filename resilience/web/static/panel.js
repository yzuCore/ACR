"use strict";
/* The panel. Text from the server is only ever added as text, never as HTML. Nothing secret is kept in the browser:
   the session is a cookie this script can't read, and only the theme is stored. */

const $ = (id) => document.getElementById(id);
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
const MARK = { ok: "●", paused: "◆", unknown: "○", degraded: "▲", down: "■" };
const WORD = { ok: "HEALTHY", paused: "PAUSED", unknown: "NO SIGNAL", degraded: "DEGRADED", down: "DOWN" };
let me = null, about = {}, view = "overview", timer = null, eyes = [];

function el(tag, words, options = {}) {
  const made = document.createElement(tag);
  if (words !== undefined && words !== null) made.textContent = words;
  for (const [key, value] of Object.entries(options)) {
    if (key === "state") made.dataset.state = value;
    else if (key.startsWith("on")) made.addEventListener(key.slice(2), value);
    else if (key in made) made[key] = value;
    else made.setAttribute(key, value);
  }
  return made;
}

async function ask(path, data) {
  const options = { credentials: "same-origin", cache: "no-store" };
  if (data) Object.assign(options, { method: "POST", body: JSON.stringify(data),
    headers: { "Content-Type": "application/json", "X-Resilience": me ? me.stamp : "" } });
  let answer;
  try {
    answer = await fetch("/api/" + path, options);
  } catch {
    throw new Error("Resilience isn't answering. Is it still running?");
  }
  const said = await answer.json().catch(() => ({}));
  if (answer.status === 401 && me) { me = null; door("sign-in", "You were signed out. Sign in again."); }
  if (!answer.ok) throw new Error(said.error || "That didn't work.");
  return said;
}

const when = (at) => new Date(at * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
function length(seconds) {
  seconds = Math.max(0, Math.round(seconds));
  for (const [size, name] of [[86400, "day"], [3600, "hour"], [60, "minute"]]) {
    if (seconds >= size) { const n = Math.floor(seconds / size); return `${n} ${name}${n === 1 ? "" : "s"}`; }
  }
  return `${seconds} second${seconds === 1 ? "" : "s"}`;
}
const bytes = (n) => (n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : Math.round(n / 1e6) + " MB");
const ms = (n) => (n >= 1000 ? (n / 1000).toFixed(1) + " s" : n >= 10 ? Math.round(n) + " ms" : n.toFixed(1) + " ms");
const FIGURES = { version: ["Version", String], running_for: ["Running for", length], latency: ["Discord latency", ms], memory: ["Memory", bytes],
  loop_ms: ["Delay", ms], db_recent_ms: ["Database", ms], db_slowest_ms: ["Slowest save", ms], command_ms: ["Commands", ms], servers: ["Servers", String],
  errors: ["Errors, 10 min", String], restarts: ["Restarts", String], jobs_down: ["Stopped jobs", (v) => v.join(", ") || "None"],
  memory_free: ["Memory free", bytes], disk_free: ["Disk free", bytes], disk_wait: ["Waiting on disk", (v) => v.toFixed(0) + "%"],
  load: ["Load", (v) => v.toFixed(2)], service: ["Service", String] };

function show(id) { for (const part of ["boot", "door", "room"]) $(part).hidden = part !== id; }
function closeEyes() { eyes.forEach((eye) => eye.stop()); eyes = []; }

/* The start -------------------------------------------------------------------------------------------- */

async function start() {
  let theme = "dark";
  try { theme = localStorage.getItem("resilience-theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"); } catch { /* storage is off */ }
  setTheme(theme);
  const checks = [["Panel", async () => { about = await ask("me"); return "version " + about.version; }],
    ["Accounts", async () => (about.first ? "none yet" : "ready")],
    ["Session", async () => { me = about.me || null; return me ? "signed in as " + me.name : "sign-in needed"; }],
    ["Watcher", async () => { if (!me) return "after sign-in"; const s = await ask("status"); if (!s.at) throw new Error("no readings yet"); return `last reading ${length(s.now - s.at)} ago`; }]];
  show("boot");
  const eye = new MachineEye($("boot-eye"), { calm });
  eyes.push(eye);
  let skipped = calm;
  const hurry = () => { skipped = true; };
  $("skip").onclick = hurry;
  addEventListener("keydown", hurry, { once: true });
  const wait = (time) => new Promise((done) => { const end = performance.now() + time; (function turn() { skipped || performance.now() >= end ? done() : setTimeout(turn, 30); })(); });
  await wait(900);
  let failed = null;
  for (const [name, check] of checks) {
    const row = el("li", name);
    $("boot-log").append(row);
    try { row.textContent = `${name}: ${await check()}`; row.className = "ok"; } catch (error) { row.textContent = `${name}: ${error.message}`; row.className = "bad"; failed = failed || (name === "Panel" && error); }
    if (failed) { eye.setState("down"); return; }
    await wait(420);
  }
  await wait(500);
  if (!skipped) { const from = performance.now(); await new Promise((done) => (function fall() { eye.dive = Math.min(1, (performance.now() - from) / 900); eye.dive < 1 ? requestAnimationFrame(fall) : done(); })()); }
  closeEyes();
  me ? room() : door(about.first ? "create" : "sign-in");
}

function setTheme(theme) {
  if (!["dark", "light", "black", "purple"].includes(theme)) theme = "dark";
  document.documentElement.dataset.theme = theme;
  $("theme").value = theme;
  try { localStorage.setItem("resilience-theme", theme); } catch { /* storage is off */ }
}

/* Signing in ------------------------------------------------------------------------------------------- */

const DOORS = {
  "sign-in": { title: "Sign in", words: "", button: "Sign in", fields: [["name", "Name", "username"], ["password", "Password", "current-password", true]] },
  create: { title: "Create account", words: "New accounts can see whether Actualic is working. An owner can give you more.", button: "Create it",
    fields: [["name", "Name", "username"], ["password", "Password, 10 characters or more", "new-password", true], ["again", "Password again", "new-password", true]] },
  code: { title: "Recovery code", words: "Use one of the codes you saved, and choose a new password.", button: "Use the code",
    fields: [["name", "Name", "username"], ["code", "Recovery code", "one-time-code"], ["new", "New password", "new-password", true]] },
};

function door(kind, note) {
  clearInterval(timer);
  const plan = DOORS[kind], form = $("door-form"), links = $("door-links");
  if ($("door").hidden) { closeEyes(); show("door"); eyes.push(new MachineEye($("door-eye"), { calm, cell: 10 })); }
  $("door").classList.remove("open");
  $("door-title").textContent = about.first ? "Create the owner" : plan.title;
  $("door-words").textContent = note || (about.first ? "Whoever sets Resilience up owns it. Keep the recovery codes somewhere safe." : plan.words);
  $("door-error").textContent = "";
  form.replaceChildren(...plan.fields.map(([name, words, complete, secret]) => {
    const label = el("label", words);
    label.append(el("input", null, { name, type: secret ? "password" : "text", autocomplete: complete, required: true, maxLength: 256, spellcheck: false }));
    return label;
  }), el("button", plan.button, { type: "submit", className: "main" }));
  form.onsubmit = async (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(form)), button = form.querySelector("button");
    if ("again" in data && data.again !== data.password) { $("door-error").textContent = "Those passwords don't match."; return; }
    delete data.again;
    if (kind === "create") data.setup = new URLSearchParams(location.hash.slice(1)).get("setup") || "";
    button.disabled = true;
    $("door-error").textContent = "";
    try {
      const said = await ask(kind, data);
      me = said;
      about.first = false;
      if (location.hash) history.replaceState(null, "", "/");
      said.codes ? keep(said.codes) : enter();
    } catch (error) {
      $("door-error").textContent = error.message;
      button.disabled = false;
      form.querySelector("input[type=password]")?.select();
    }
  };
  links.replaceChildren();
  const go = (words, to) => links.append(el("button", words, { type: "button", className: "quiet", onclick: () => door(to) }));
  if (!about.first) {
    if (about.oauth) links.append(el("button", "Use Discord", { type: "button", onclick: () => { location.href = "/oauth/discord"; } }));
    if (kind !== "sign-in") go("Sign in", "sign-in");
    if (kind !== "create") go("Create account", "create");
    if (kind !== "code") go("Use a recovery code", "code");
  }
  form.querySelector("input").focus();
}

function keep(codes) {
  $("door-title").textContent = "Save these codes";
  $("door-words").textContent = "Each one gets you in once if you forget your password. They won't be shown again.";
  const list = el("ul", null, { className: "codes" });
  list.append(...codes.map((code) => el("li", code)));
  $("door-form").replaceChildren(list, el("button", "I've saved them", { type: "submit", className: "main" }));
  $("door-form").onsubmit = (event) => { event.preventDefault(); enter(); };
  $("door-links").replaceChildren();
}

async function enter() {
  if (!calm && eyes[0]) {
    $("door").classList.add("open");
    const from = performance.now();
    await new Promise((done) => (function fall() { eyes[0].dive = Math.min(1, (performance.now() - from) / 750); eyes[0].dive < 1 ? requestAnimationFrame(fall) : done(); })());
  }
  room();
}

/* The room --------------------------------------------------------------------------------------------- */

const VIEWS = { overview: ["Overview", () => true, overview], incidents: ["Incidents", () => true, incidents],
  readings: ["Readings", () => me.can.readings, readings], accounts: ["Accounts", () => me.can.accounts, accounts], you: ["You", () => true, you] };

function room() {
  closeEyes();
  show("room");
  $("me").textContent = `${me.name} · ${me.role}`;
  $("leave").onclick = async () => { await ask("sign-out", {}).catch(() => {}); me = null; door("sign-in"); };
  $("theme").onchange = (event) => setTheme(event.target.value);
  go("overview");
}

function go(name) {
  view = name;
  clearInterval(timer);
  closeEyes();
  $("nav").replaceChildren(...Object.entries(VIEWS).filter(([, v]) => v[1]()).map(([key, v]) => {
    const button = el("button", v[0], { type: "button", onclick: () => go(key) });
    if (key === name) button.setAttribute("aria-current", "page");
    return button;
  }));
  $("view").replaceChildren(el("p", "Reading…", { className: "dim" }));
  const draw = async () => {
    try { await VIEWS[name][2](name === view); } catch (error) { if (me && view === name) { closeEyes(); $("view").replaceChildren(el("p", error.message, { className: "error" })); } }
  };
  draw();
  if (name === "overview") timer = setInterval(() => document.hidden || draw(), 15000);
}

function stateWord(state) { return el("span", `${MARK[state]} ${WORD[state]}`, { className: "state" }); }

async function overview() {
  const found = await ask("status");
  if (view !== "overview") return;
  let banner = $("banner");
  if (!banner) {
    banner = el("section", null, { id: "banner", className: "banner" });
    const canvas = el("canvas", null, { "aria-hidden": "true" }), words = el("div");
    words.append(el("h1", "", { id: "headline" }), el("p", "", { id: "when", className: "dim" }));
    banner.append(canvas, words);
    $("view").replaceChildren(banner, el("div", null, { id: "parts", className: "grid" }), el("div", null, { id: "more" }));
    eyes.push(new MachineEye(canvas, { calm, cell: 7 }));
  }
  eyes[0].setState(found.state);
  banner.dataset.state = found.state;
  $("headline").replaceChildren(stateWord(found.state));
  $("when").textContent = found.at ? `Last reading ${length(found.now - found.at)} ago` : "No readings yet. The first one takes a few seconds.";
  $("parts").replaceChildren(...found.parts.map((part) => {
    const tile = el("section", null, { className: "tile", state: part.state }), head = el("h2", part.label);
    head.append(stateWord(part.state));
    tile.append(head, el("p", part.words));
    if (part.cause) tile.append(el("p", part.cause + ".", { className: "dim" }));
    if (part.advice) tile.append(el("p", part.advice, { className: "dim" }));
    const list = el("dl");
    for (const [key, [words, shape]] of Object.entries(FIGURES)) {
      const value = part.figures?.[key];
      if (value !== undefined && value !== null && !(Array.isArray(value) && !value.length)) list.append(el("dt", words), el("dd", shape(value)));
    }
    if (list.children.length) tile.append(list);
    return tile;
  }));
  const more = [];
  if (found.needs && Object.keys(found.needs).length) {
    const map = el("p", null, { className: "map" });
    map.append(...Object.entries(found.needs).map(([key, needs]) => el("span", `${found.parts.find((p) => p.key === key)?.label || key} needs ${needs.join(" and ")}`)));
    more.push(map);
  }
  for (const warning of found.warnings || []) more.push(el("p", `▲ ${warning.label}: ${warning.words}`));
  $("more").replaceChildren(...more);
}

async function incidents() {
  const rows = await ask("incidents");
  const parts = [el("h1", "Incidents")];
  if (!rows.length) parts.push(el("p", "Nothing has gone wrong since Resilience started watching.", { className: "dim" }));
  else {
    const table = el("table"), box = el("div", null, { className: "wide" }), head = el("tr");
    head.append(...["Part", "What happened", "Began", "Lasted", ""].map((words) => el("th", words, { scope: "col" })));
    table.append(head, ...rows.map((row) => {
      const line = el("tr", null, { state: row.state }), name = el("td"), words = el("td", row.title), open = el("td");
      name.append(el("span", `${MARK[row.state]} `, { className: "state" }), row.label);
      if (row.cause) words.append(el("br"), el("span", row.cause, { className: "dim" }));
      if (me.can.health) open.append(el("button", "Open", { type: "button", onclick: () => incident(row) }));
      line.append(name, words, el("td", when(row.opened)), el("td", row.closed ? length(row.closed - row.opened) : "Still open"), open);
      return line;
    }));
    box.append(table);
    parts.push(box, el("div", null, { id: "incident" }));
  }
  if (view === "incidents") $("view").replaceChildren(...parts);
}

async function incident(row) {
  const place = $("incident");
  let found;
  try { found = await ask("incidents/" + row.id); } catch (error) { place.replaceChildren(el("p", error.message, { className: "error" })); return; }
  const tile = el("section", null, { className: "tile", state: row.state, tabIndex: -1 }), head = el("h2", `${found.label}: ${row.title}`), list = el("ol", null, { className: "timeline" });
  head.append(stateWord(row.state));
  list.append(...found.timeline.map((step) => el("li", `${when(step.at)}  ${step.words}`)));
  tile.append(head, el("p", found.advice, { className: "dim" }), list);
  if (found.blackbox?.length) {
    tile.append(el("h3", `Black box: ${found.blackbox.length} readings from before and during`));
    for (const [key, words] of [["latency", "Discord latency"], ["db_recent_ms", "Database"], ["memory", "Memory"]]) tile.append(...chart(words, found.blackbox.filter((r) => r[key] != null).map((r) => [r.at, r[key]]), FIGURES[key][1]));
    if (found.log.length) tile.append(el("div", found.log.map(([at, level, words]) => `${when(at)}  ${level.padEnd(8)} ${words}`).join("\n"), { className: "log", tabIndex: 0 }));
  }
  place.replaceChildren(tile);
  tile.focus();
}

function chart(words, points, shape) {
  if (points.length < 2) return [];
  const values = points.map((p) => p[1]), low = Math.min(...values), high = Math.max(...values), from = points[0][0], span = points.at(-1)[0] - from || 1;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  svg.setAttribute("viewBox", "0 0 1000 70");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "line");
  svg.setAttribute("role", "img");
  const said = `${words}: ${shape(low)} to ${shape(high)}, now ${shape(values.at(-1))}`;
  svg.setAttribute("aria-label", said);
  line.setAttribute("points", points.map(([at, v]) => `${(((at - from) / span) * 1000).toFixed(1)},${(64 - ((v - low) / (high - low || 1)) * 58).toFixed(1)}`).join(" "));
  svg.append(line);
  return [el("p", said, { className: "dim" }), svg];
}

async function readings() {
  const found = await ask("trends"), grid = el("div", null, { className: "grid" });
  grid.append(...Object.entries(found).map(([name, lines]) => {
    const tile = el("section", null, { className: "tile", state: "paused" });
    tile.append(el("h2", name));
    for (const [key, words] of [["latency", "Discord latency"], ["memory", "Memory"], ["db_recent_ms", "Database"], ["loop_ms", "Delay"]]) tile.append(...chart(words, lines[key] || [], FIGURES[key][1]));
    return tile;
  }));
  if (view === "readings") $("view").replaceChildren(el("h1", "The last day"), Object.keys(found).length ? grid : el("p", "No readings yet.", { className: "dim" }));
}

async function accounts() {
  const { roles, accounts: rows } = await ask("accounts");
  const note = el("p", "", { className: "error", role: "alert" }), table = el("table"), head = el("tr"), box = el("div", null, { className: "wide" });
  const change = async (data) => { try { await ask("accounts", data); await accounts(); } catch (error) { await accounts(); $("view").querySelector("[role=alert]").textContent = error.message; } };
  head.append(...["Name", "Role", "Signs in with", ""].map((words) => el("th", words, { scope: "col" })));
  table.append(head, ...rows.map((row) => {
    const line = el("tr"), role = el("td"), pick = el("select", null, { "aria-label": `Role for ${row.name}`, onchange: (e) => change({ id: row.id, role: e.target.value }) }), last = el("td");
    pick.append(...roles.map((name) => el("option", name, { value: name })));
    pick.value = row.role;
    role.append(pick);
    last.append(el("button", row.disabled ? "Turn on" : "Turn off", { type: "button", onclick: () => change({ id: row.id, disabled: !row.disabled }) }));
    line.append(el("td", row.name + (row.disabled ? " (off)" : "")), role, el("td", [row.password && "Password", row.discord && "Discord"].filter(Boolean).join(" and ")), last);
    return line;
  }));
  box.append(table);
  if (view === "accounts") $("view").replaceChildren(el("h1", "Accounts"), note, box, el("p", "Changing a role or turning an account off signs that person out straight away.", { className: "dim" }));
}

async function you() {
  const tile = el("section", null, { className: "tile", state: "paused" }), form = el("form"), note = el("p", "", { className: "error", role: "alert" });
  for (const [name, words, complete] of [["password", "Current password", "current-password"], ["new", "New password, 10 characters or more", "new-password"]]) {
    const label = el("label", words);
    label.append(el("input", null, { name, type: "password", autocomplete: complete, required: true, maxLength: 256 }));
    form.append(label);
  }
  form.append(el("button", "Change password", { type: "submit", className: "main" }));
  form.onsubmit = async (event) => {
    event.preventDefault();
    try {
      me = await ask("password", Object.fromEntries(new FormData(form)));
      const list = el("ul", null, { className: "codes" });
      list.append(...me.codes.map((code) => el("li", code)));
      tile.replaceChildren(el("h2", "Password changed"), el("p", "Your old recovery codes no longer work. Save these new ones; they won't be shown again."), list);
    } catch (error) { note.textContent = error.message; }
  };
  tile.append(el("h2", "Change your password"), form, note);
  const parts = [el("h1", `${me.name} · ${me.role}`), tile];
  if (about.oauth && !me.discord) parts.push(el("p", "Link Discord to sign in with it next time. Resilience keeps only a fingerprint of your Discord ID.", { className: "dim" }), el("button", "Link Discord", { type: "button", onclick: () => { location.href = "/oauth/discord"; } }));
  $("view").replaceChildren(...parts);
}

start();
