"use strict";
/* Vektor UI. Plain JS, no build step. Data comes from /api/stream (SSE); actions go to /api/action. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const el = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v;
    else if (k === "html") e.innerHTML = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
};
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const fmt = (x, d = 2) => (x == null || !isFinite(x) ? "—" : (x >= 0 ? "+" : "") + Number(x).toFixed(d));

async function api(path) {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
  return r.json();
}
async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Vektor": "1" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok || j.ok === false) throw new Error(j.error || r.statusText);
  return j;
}
async function act(kind, value, quiet) {
  try { return (await post("/api/action", { kind, value })).result; }
  catch (e) { if (!quiet) toast(e.message, "error"); throw e; }
}
function toast(text, kind = "info", ms = 4200) {
  const t = el("div", { class: "toast " + kind }, text);
  const box = $("#toasts");
  box.append(t);
  while (box.children.length > 3) box.firstElementChild.remove();   // keep the pile short
  setTimeout(() => t.remove(), ms);
}

/* Game artwork: /api/art/<game>/<icon|logo|hero> always answers, with your picture, the installed
   game's icon, art from your own launcher (fetched or cached on this PC), art included with this build,
   Vektor's own drawing or the game's name, in that order (vektor/games/art.py). */
const iconCache = {};
let iconVer = 0;
const artUrl = (k, role) => `/api/art/${k}/${role}?v=${iconVer}`;
function gameIcon(k, cls = "") {
  const g = META?.games[k] || { short: "?" };
  const wrap = el("span", { class: "gicon " + cls, title: g.name || "" });
  const mono = () => { wrap.classList.add("mono"); wrap.textContent = g.short; };
  if (iconCache[k] === false || k === "test" || k === "replay") { mono(); return wrap; }
  const img = el("img", { src: artUrl(k, "icon"), alt: "", width: 64, height: 64 });
  img.onerror = () => { iconCache[k] = false; img.remove(); mono(); };       // last resort: the short name
  wrap.append(img);
  return wrap;
}
let artState = { version: -1 };
async function refreshArt() {
  try {
    const r = await api("/api/art");
    if (r.version !== artState.version && artState.version !== -1) { iconVer++; Object.keys(iconCache).forEach(k => delete iconCache[k]); renderGames(true); }
    artState = r;
    renderArtTable();
  } catch (_) { /* artwork is decoration; ignore */ }
}
function renderArtTable() {
  const box = $("#artTable"); if (!box || !artState.games) return;
  const word = { custom: "yours", installed: "installed game", official: "from your launcher", "steam library": "Steam library",
    "xbox app": "Xbox app", gog: "GOG", included: "included", bundled: "Vektor art", name: "name only" };
  box.innerHTML = Object.entries(artState.games).map(([k, r]) =>
    `<span class="k">${(META.games[k] || {}).short || k}</span><span class="v">icon: ${word[r.icon.source]} · logo: ${word[r.logo.source]} · hero: ${word[r.hero.source]}</span>`).join("");
}

/* ------------------------------------------------------------------ slider */
class Slider {
  constructor(node, o = {}) {
    this.n = node;
    const d = node.dataset;
    this.min = o.min ?? +d.min ?? 0; this.max = o.max ?? +d.max ?? 1; this.step = o.step ?? +(d.step || 0.01);
    this.unit = o.unit ?? d.unit ?? ""; this.def = o.def; this.bipolar = !!o.bipolar;
    this.format = o.format || (v => (Number.isInteger(this.step) ? Math.round(v) : (+v).toFixed(this.step < 0.1 ? 2 : 1)) + this.unit);
    this.onInput = o.onInput || (() => {}); this.onChange = o.onChange || this.onInput;
    node.innerHTML = "";
    node.tabIndex = 0; node.setAttribute("role", "slider");
    node.setAttribute("aria-valuemin", this.min); node.setAttribute("aria-valuemax", this.max);
    if (o.label) node.setAttribute("aria-label", o.label);
    this.trk = el("div", { class: "trk" }); this.fill = el("div", { class: "fill" });
    this.thumb = el("div", { class: "thumb" }); this.val = el("div", { class: "val" });
    this.trk.append(this.fill);
    if (this.def != null) { this.defMark = el("div", { class: "def" }); this.trk.append(this.defMark); }
    this.trk.append(this.thumb); node.append(this.trk, this.val);
    this.v = o.value ?? this.min; this.render();
    const move = e => {
      const r = this.trk.getBoundingClientRect();
      this.set(this.min + clamp((e.clientX - r.left) / r.width, 0, 1) * (this.max - this.min), true);
    };
    node.addEventListener("pointerdown", e => {
      if (e.target === this.val || this.off) return;
      node.setPointerCapture(e.pointerId); node.classList.add("drag"); this.dragging = true; move(e);
    });
    node.addEventListener("pointermove", e => { if (this.dragging) move(e); });
    const end = () => { if (this.dragging) { this.dragging = false; node.classList.remove("drag"); this.onChange(this.v); } };
    node.addEventListener("pointerup", end); node.addEventListener("pointercancel", end);
    node.addEventListener("dblclick", () => { if (this.def != null && !this.off) { this.set(this.def, true); this.onChange(this.v); } });
    node.addEventListener("keydown", e => {
      if (this.off) return;
      const big = e.shiftKey ? 10 : 1;
      if (e.key === "ArrowRight" || e.key === "ArrowUp") this.set(this.v + this.step * big, true);
      else if (e.key === "ArrowLeft" || e.key === "ArrowDown") this.set(this.v - this.step * big, true);
      else if (e.key === "Home") this.set(this.min, true);
      else if (e.key === "End") this.set(this.max, true);
      else return;
      e.preventDefault(); clearTimeout(this._kt); this._kt = setTimeout(() => this.onChange(this.v), 250);
    });
  }
  set(v, user) {
    v = clamp(Math.round(v / this.step) * this.step, this.min, this.max);
    v = +v.toFixed(6);
    if (v === this.v && !user) return;
    this.v = v; this.render();
    if (user) this.onInput(v);
  }
  value(v) { if (!this.dragging && document.activeElement !== this.n) this.set(v, false); }
  pct(v) { return (v - this.min) / (this.max - this.min) * 100; }
  render() {
    const p = this.pct(this.v);
    if (this.bipolar) { const z = this.pct(0); this.fill.style.left = Math.min(p, z) + "%"; this.fill.style.width = Math.abs(p - z) + "%"; }
    else { this.fill.style.left = "0"; this.fill.style.width = p + "%"; }
    this.thumb.style.left = p + "%";
    if (this.defMark) this.defMark.style.left = this.pct(this.def) + "%";
    this.val.textContent = this.format(this.v);
    this.n.setAttribute("aria-valuenow", this.v);
    this.n.setAttribute("aria-valuetext", this.val.textContent);
  }
  disable(off) {
    this.off = !!off;
    this.n.classList.toggle("disabled", this.off);
    this.n.setAttribute("aria-disabled", this.off ? "true" : "false");
    this.n.tabIndex = this.off ? -1 : 0;
  }
}

/* ------------------------------------------------------------------ state */
let S = null, META = null;
const AXES = ["surge", "sway", "heave", "pitch", "roll", "yaw"];
const AXIS_LABEL = { surge: "Surge", sway: "Sway", heave: "Heave", pitch: "Pitch", roll: "Roll", yaw: "Yaw" };
const HIST = 900, HIST_S = 10;     // keep up to 900 snapshots, draw the last 10 seconds by their timestamps
const hist = { t: [], out: {}, pose: {}, inp: {} };
AXES.forEach(a => { hist.out[a] = []; hist.pose[a] = []; hist.inp[a] = []; });
const ggTrail = [];
let lastEvent = 0;

function inputFor(axis, inputs) {
  if (!inputs) return 0;
  return { surge: inputs.surge, sway: inputs.sway, heave: inputs.heave, pitch: inputs.surge, roll: inputs.sway, yaw: inputs.yaw }[axis] || 0;
}
function push(arr, v) { arr.push(v); if (arr.length > HIST) arr.shift(); }

function onSnapshot(s) {
  if (S && s.t < S.t - 0.5) { hist.t.length = 0; AXES.forEach(a => { hist.out[a].length = hist.pose[a].length = hist.inp[a].length = 0; }); }   // engine restarted
  S = s;
  push(hist.t, s.t);
  for (const a of AXES) {
    push(hist.out[a], s.out[a]); push(hist.pose[a], s.pose[a]); push(hist.inp[a], clamp(inputFor(a, s.inputs), -1.5, 1.5));
  }
  if (s.sample) { ggTrail.push([s.sample.sway_g, s.sample.surge_g]); if (ggTrail.length > 45) ggTrail.shift(); }
  for (const [seq, kind, text] of s.events || []) if (seq > lastEvent) { lastEvent = seq; if (seq > 0 && started) toast(text, kind); }
  updateChrome();
}
let started = false;

function connectStream() {
  const es = new EventSource("/api/stream");
  es.onmessage = e => { try { onSnapshot(JSON.parse(e.data)); stream.ok = true; stream.at = performance.now(); } catch (_) {} };
  es.onerror = () => { stream.ok = false; $("#statePill").textContent = "OFFLINE"; $("#statePill").className = "state-pill offline"; $("#armGroup").dataset.state = "offline"; };
}

/* ------------------------------------------------------------------ nav */
let page = "drive";
$$("#nav button").forEach(b => b.addEventListener("click", () => show(b.dataset.page)));
function show(p) {
  page = p;
  $$("#nav button").forEach(b => b.classList.toggle("on", b.dataset.page === p));
  $$(".page").forEach(x => x.classList.toggle("on", x.id === "page-" + p));
  if (p === "rig") refreshPorts();
  if (p === "rec") { loadRecordings(); if (window.Dash) Dash.loadSessions(); if (window.VTools) VTools.loadFlight(); }
  if (p === "games") { renderGames(true); refreshArt(); }
  if (p === "settings") refreshArt();
  if (p === "tune") loadProfile(tuneGame);
  if (p === "garage" && window.Garage) Garage.show();
  resizeCanvases();
}

/* ------------------------------------------------------------------ top bar */
const intensityTop = new Slider($("#intensityTop"), { min: 0, max: 100, step: 1, unit: "%", value: 60, def: 60,
  onInput: v => setIntensity(v), onChange: v => setIntensity(v) });
let _it;
function setIntensity(v) { clearTimeout(_it); _it = setTimeout(() => act("settings", { intensity: v / 100 }, true).catch(() => {}), 60); }

$("#armBtn").addEventListener("click", async () => {
  if (!S) return;
  const st = S.safety.state;
  if (st === "off") { try { await act("arm"); } catch (_) {} }
  else await act("disarm").catch(() => {});
});
function stopPressed() {
  const b = $("#stopBtn");
  b.classList.remove("hit"); void b.offsetWidth; b.classList.add("hit");      // a short flash so the press registers
  return act("estop", null, true).catch(() => {});
}
$("#stopBtn").addEventListener("click", stopPressed);
document.addEventListener("keydown", e => { if (e.key === "Escape") stopPressed(); });

function updateChrome() {
  const s = S;
  const st = s.safety.state;
  const pill = $("#statePill");
  pill.className = "state-pill " + st;
  pill.textContent = { off: "DISARMED", arming: "ARMING", live: "LIVE", parked: "PARKED", ending: "PARKING" }[st] || st.toUpperCase();
  const arm = $("#armBtn");
  arm.classList.toggle("armed", st !== "off");
  arm.firstElementChild.textContent = st === "off" ? "ARM" : "DISARM";
  arm.disabled = !s.rig.connected;
  arm.title = !s.rig.connected ? "Connect a rig on the Rig page to arm it" : st === "off" ? "Let the rig move with the game" : "Ease the rig back to centre and stop sending motion";
  $("#armGroup").dataset.state = st;
  // STOP always works (button and Esc), but it only looks urgent while something could move or is playing:
  // armed, arming or parking, a live rig, a test signal or a replay. Otherwise it shows that everything is stopped.
  const busy = st !== "off" || s.rig.armed || !!s.test || !!s.replay;
  const stop = $("#stopBtn");
  if (stop.classList.contains("idle") === busy) {
    stop.classList.toggle("idle", !busy);
    stop.firstElementChild.textContent = busy ? "STOP" : "STOPPED";
    stop.title = busy ? "Stop now (Esc)" : "Nothing is moving or playing. STOP still works any time (Esc).";
  }
  intensityTop.value(Math.round(s.settings.intensity * 100));
  const g = s.guard, gn = $("#guardNote");
  if (gn) {
    const on = !!(g && g.active);
    gn.classList.toggle("hidden", !on);
    if (on) { gn.replaceChildren(el("b", {}, "Held at the rig's physical limit"), ` (${Math.round(g.kept * 100)} % of the move kept). ${g.why}`); }
  }

  const chip = $("#gameChip");
  const shown = s.game || (s.selected !== "auto" ? s.selected : null);
  if (shown !== chip.dataset.g) {
    chip.dataset.g = shown || "";
    const old = $("#gameIcon");
    const ic = shown ? gameIcon(shown) : el("span", { class: "gicon mono hidden" });
    ic.id = "gameIcon"; old.replaceWith(ic);
    const real = shown && !["test", "replay"].includes(shown);
    chip.style.setProperty("--chip-hero", real ? `url("${artUrl(shown, "hero")}")` : "none");
    chip.classList.toggle("has-art", !!real);
  }
  chip.classList.toggle("live", s.fresh);
  chip.classList.toggle("paused", !!s.game && !s.fresh);
  const feed = s.game && s.sources.feeds[s.game];
  $("#gameName").textContent = s.game_name || (s.selected && s.selected !== "auto" ? META?.games[s.selected]?.name : "Waiting for a game");
  $("#gameSub").textContent = !s.game ? (s.selected === "auto" ? "Start a supported game and Vektor picks it up" : "Waiting for data")
    : s.fresh ? `${feed ? feed.rate.toFixed(0) : "—"} Hz · ${s.sample?.speed != null ? Math.round(s.sample.speed * 3.6) + " km/h" : ""}`
    : s.paused ? "Paused, the rig holds neutral" : "Running, waiting for telemetry";
  if (s.game === "test" && s.test) $("#gameSub").textContent = `Test motion on ${s.test.axis === "all" ? "all axes" : AXIS_LABEL[s.test.axis]}, started on the Rig page`;
  $("#stopTestTop").classList.toggle("hidden", !s.test);

  const rp = $("#rigPill");
  rp.className = "pill " + (s.rig.connected ? (st === "live" ? "ok" : "warn") : "");
  rp.lastElementChild.textContent = s.rig.connected ? `${s.rig.title} · ${s.rig.port === "SIM" ? "simulator" : s.rig.port}` : "No rig connected";
  $("#perf").textContent = `loop ${s.perf.loop_hz.toFixed(0)} Hz · cpu ${s.perf.cpu.toFixed(1)}%`;
}

/* ------------------------------------------------------------------ canvases */
function fitCanvas(c) {
  const r = c.getBoundingClientRect(), d = window.devicePixelRatio || 1;
  if (!r.width) return null;
  const w = Math.round(r.width * d), h = Math.round(r.height * d);
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  const g = c.getContext("2d"); g.setTransform(d, 0, 0, d, 0, 0);
  return { g, w: r.width, h: r.height };
}
function resizeCanvases() {   // canvases read their size every frame; the enlarged rig view needs the header height
  const top = document.querySelector("header.top");
  if (top) document.documentElement.style.setProperty("--top-h", top.offsetHeight + "px");
}
window.addEventListener("resize", resizeCanvases);

function renderActuators() {      // the same pose the drawing uses, converted the way the driver would
  const row = $("#actRow"); if (!S || !window.RigMath) return;
  const f = vizFrame(), v = rigViews.rigCanvas, would = f.mode === "preview" || f.mode === "demo";
  const pose = (v && v.shownPose) || f.pose || ZERO;           // the same instant the drawing shows
  const tag = would ? " (preview)" : f.mode === "lost" ? " (last known)" : "";
  if (S.rig.kind === "sfx4") {
    const p = RigMath.sfx4Pose(pose, S.rig.config, S.sfx4_spacing);
    if (row.dataset.mode !== "4") { row.dataset.mode = "4"; row.className = "act-row"; row.innerHTML = ["FL", "FR", "RL", "RR"].map(n => `<div class="act"><small>${n}</small><b>—</b><em></em></div>`).join(""); }
    const fb = S.rig.connected && S.rig.device ? S.rig.device.positions : null;
    if (p) $$(".act", row).forEach((a, i) => {
      a.querySelector("b").textContent = p.actuators[i].toFixed(1) + " mm";
      a.querySelector("em").textContent = fb ? `reported ${fb[i].toFixed(1)}` : "no feedback";
    });
    $("#platHint").textContent = (p && p.scale < 0.999 ? `Stroke-limited ×${p.scale.toFixed(2)} · ` : "") + "Actuator command" + tag;
  } else {
    const k = { order: S.rig.order, use: S.rig.use, invert: S.rig.invert }, lanes = RigMath.knaufLanes(pose, k);
    const key = "6:" + k.order.join(",");
    if (row.dataset.mode !== key) { row.dataset.mode = key; row.className = "act-row six"; row.innerHTML = k.order.map((n, i) => `<div class="act"><small>${i + 1} · ${n}</small><b>—</b></div>`).join(""); }
    $$(".act b", row).forEach((b, i) => b.textContent = lanes[i]);
    $("#platHint").textContent = "Lane values 0–4094" + tag;
  }
}

function renderMeters() {
  const box = $("#meters"); if (!S) return;
  if (!box.children.length) {
    for (const a of AXES) box.append(el("div", { class: "meter", "data-a": a, onmouseenter: () => { hoverAxis = a; }, onmouseleave: () => { hoverAxis = null; } }, el("span", {}, AXIS_LABEL[a]),
      el("div", { class: "bar" }, el("div", { class: "f" }), el("div", { class: "k" })), el("b", {}, "0")));
  }
  const rigAxes = S.rig.axes || [];
  const armed = ["arming", "live", "parked", "ending"].includes(S.safety.state);
  const preview = !armed && S.fresh;
  $("#metersHint").textContent = armed ? "Sent to the rig" : preview ? "Preview: rig not armed, nothing sent" : "Nothing sent";
  box.classList.toggle("preview", preview);
  for (const m of box.children) {
    const a = m.dataset.a, has = rigAxes.includes(a);
    const v = preview ? (S.target || {})[a] || 0 : S.out[a];
    m.classList.toggle("off", !has);
    // one knob at the axis's position (left = negative, right = positive), with a faint trail from the centre
    const f = m.querySelector(".f"), k = m.querySelector(".k");
    const x = has ? clamp(v, -1, 1) * 50 : 0;
    f.style.left = (x < 0 ? 50 + x : 50) + "%"; f.style.width = Math.abs(x) + "%";
    k.style.left = (50 + x) + "%";
    k.style.display = has ? "" : "none";
    m.querySelector("b").textContent = has ? (preview ? "(" + Math.round(v * 100) + "%)" : Math.round(v * 100) + "%") : "n/a";
    m.title = has ? (preview ? `${AXIS_LABEL[a]}: would be ${Math.round(v * 100)}% of its range if armed (hollow knob: nothing is sent).`
      : `${AXIS_LABEL[a]}: ${Math.round(v * 100)}% of its range, sent to the rig.`) : `${AXIS_LABEL[a]}: this rig can't move this axis`;
  }
}

function drawGG() {
  const f = fitCanvas($("#gg")); if (!f) return;
  const { g, w, h } = f; g.clearRect(0, 0, w, h);
  const cx = w / 2, cy = h / 2, R = Math.min(w, h) / 2 - 14, G = 2.0;
  g.strokeStyle = TC.line2 || "#26324A"; g.globalAlpha = 0.6; g.lineWidth = 1;
  for (const r of [0.5, 1, 1.5, 2]) { g.beginPath(); g.arc(cx, cy, R * r / G, 0, 7); g.stroke(); }
  g.beginPath(); g.moveTo(cx - R, cy); g.lineTo(cx + R, cy); g.moveTo(cx, cy - R); g.lineTo(cx, cy + R); g.stroke();
  g.globalAlpha = 1; g.fillStyle = TC.mut || "#8A96AD"; g.font = "10px " + (TC.mono || "monospace");
  g.fillText("1g", cx + R / G + 3, cy - 3); g.fillText("2g", cx + R + 3 - 16, cy - 3);
  g.fillText("ACCEL", cx + 4, cy - R + 10); g.fillText("BRAKE", cx + 4, cy + R - 3);
  ggTrail.forEach(([x, y], i) => {
    const a = (i + 1) / ggTrail.length;
    g.fillStyle = `rgba(${TC.accRgb || "34,211,238"},${a * 0.5})`;
    g.beginPath(); g.arc(cx + clamp(x, -G, G) / G * R, cy - clamp(y, -G, G) / G * R, 2 + a * 2, 0, 7); g.fill();
  });
  if (ggTrail.length) {
    const [x, y] = ggTrail[ggTrail.length - 1];
    g.fillStyle = TC.text || "#fff"; g.shadowColor = TC.acc || "#22D3EE"; g.shadowBlur = 16;
    g.beginPath(); g.arc(cx + clamp(x, -G, G) / G * R, cy - clamp(y, -G, G) / G * R, 6, 0, 7); g.fill(); g.shadowBlur = 0;
  }
  const sp = S?.sample?.speed;
  $("#speedHint").textContent = sp != null && S.fresh ? `${Math.round(sp * 3.6)} km/h` : "—";
}

function drawScope(canvas, series, range = 1.2) {
  const f = fitCanvas(canvas); if (!f) return;
  const { g, w, h } = f; g.clearRect(0, 0, w, h);
  g.strokeStyle = TC.line2 || "#26324A"; g.globalAlpha = 0.5; g.lineWidth = 1;
  for (const y of [-1, -0.5, 0, 0.5, 1]) { const py = h / 2 - y / range * h / 2; g.beginPath(); g.moveTo(0, py); g.lineTo(w, py); g.stroke(); }
  for (let i = 1; i < 10; i++) { const px = w * i / 10; g.beginPath(); g.moveTo(px, 0); g.lineTo(px, h); g.stroke(); }
  g.globalAlpha = 1;
  for (const s of series) {
    const d = s.data; if (!d.length) continue;
    g.strokeStyle = s.color; g.lineWidth = s.width || 1.6; g.lineJoin = "round"; g.lineCap = "round";
    g.setLineDash(s.dash || []);
    if (s.glow) { g.shadowColor = s.color; g.shadowBlur = 8; }
    g.beginPath();
    const T = hist.t, tEnd = T[T.length - 1];
    let started = false, x0 = 0, x1 = 0;
    for (let i = 0; i < d.length; i++) {
      const age = tEnd - T[T.length - d.length + i];
      if (!(age <= HIST_S)) continue;                      // only the last 10 s, by time
      const x = w - age / HIST_S * w, y = h / 2 - clamp(d[i], -range, range) / range * h / 2;
      if (!started) x0 = x;
      started ? g.lineTo(x, y) : g.moveTo(x, y); started = true; x1 = x;
    }
    g.stroke(); g.shadowBlur = 0; g.setLineDash([]);
    if (s.fill && started) {                                // shade between the line and zero, so this trace reads as an area
      g.lineTo(x1, h / 2); g.lineTo(x0, h / 2); g.closePath();
      g.globalAlpha = 0.16; g.fillStyle = s.color; g.fill(); g.globalAlpha = 1;
    }
  }
}
let TC = {};          // theme colours for the canvases, refreshed when the theme changes
function readThemeColors() {
  const cs = getComputedStyle(document.documentElement), v = n => cs.getPropertyValue(n).trim();
  TC = { acc: v("--acc"), acc2: v("--acc2"), mut: v("--mut"), dim: v("--dim"), line2: v("--line2"), text: v("--text"),
    accRgb: v("--acc-rgb"), mono: v("--mono"), input: v("--c-input"),
    axes: Object.fromEntries(AXES.map(a => [a, v("--c-" + a)])) };
  $("#legendDrive").replaceChildren(...AXES.map(a => el("span", { "data-a": a }, el("i", { style: `background:${TC.axes[a]}` }), AXIS_LABEL[a])));
  for (const k in rigViews) rigViews[k].themeChanged();
}

/* rig views (drive page + rig page preview): display only, each with its own camera */
let RIGDATA = null;
const rigViews = {};
async function loadRigData() {
  try {
    RIGDATA = { hexCad: await api("assets/hex_cad.json") };
  } catch (e) { console.warn("rig data", e); }
}
function rigView(id) {
  if (!rigViews[id] && window.RigView) rigViews[id] = new window.RigView($("#" + id), { id });
  return rigViews[id];
}
function spacingOf(L) {        // same numbers as rigs_config.sfx4_spacing, for a draft that isn't applied yet
  const p = L.positions, zf = (p.fl[1] + p.fr[1]) / 2, zr = (p.rl[1] + p.rr[1]) / 2;
  const wf = p.fl[0] - p.fr[0], wr = p.rl[0] - p.rr[0];
  const off = Math.max(Math.abs(p.fl[1] - p.fr[1]), Math.abs(p.rl[1] - p.rr[1]), Math.abs(wf - wr), Math.abs((p.fl[0] + p.fr[0]) - (p.rl[0] + p.rr[0])));
  return { length: zf - zr, width: (wf + wr) / 2, warning: off > 2 ? "not a rectangle" : null };
}
function rigCfg(draft) {
  if (S.rig.kind === "sfx4") {
    const layout = (draft && draft.sfx) || S.sfx4_layout;
    return { kind: "sfx4", layout, config: S.rig.config, spacing: draft && draft.sfx ? spacingOf(layout) : S.sfx4_spacing };
  }
  return { kind: "knauf6", layout: (draft && draft.hex) || S.hex_layout, cad: RIGDATA.hexCad,
    knauf: { order: S.rig.order, use: S.rig.use, invert: S.rig.invert } };
}
const ZERO = { surge: 0, sway: 0, heave: 0, pitch: 0, roll: 0, yaw: 0 };
let stream = { ok: false, at: 0 };
/* What the drawing represents right now. Armed: the command after safety. Disarmed with data: what the rig
   would do (preview). Otherwise neutral with a reason. A local preview never posts anything. */
function vizFrame() {
  const age = (performance.now() - stream.at) / 1000;
  if (demo.on) return { key: "demo", t: performance.now() / 1000, pose: demo.pose(), mode: "demo", tone: "info",
    label: "SCREEN PREVIEW · NOTHING SENT", sub: `${demo.axis === "all" ? "All axes" : AXIS_LABEL[demo.axis]} · stops in ${Math.max(0, demo.left()).toFixed(0)} s` };
  if (!stream.ok || age > 2) return { key: "lost", t: 0, pose: null, mode: "lost", tone: "bad",
    label: `NO CONNECTION TO VEKTOR · LAST UPDATE ${age > 99 ? ">99" : age.toFixed(0)} s AGO`, sub: "Showing the last pose received; the rig's real state is unknown here" };
  const st = S.safety.state, armed = ["arming", "live", "parked", "ending"].includes(st);
  const fb = S.rig.kind === "sfx4" && S.rig.connected && S.rig.device ? S.rig.device.positions : null;
  const where = S.rig.port === "SIM" ? "SIMULATOR" : "RIG";
  if (armed) {
    const what = { arming: "ARMING", live: "LIVE", parked: "PARKED, NO DATA", ending: "PARKING" }[st];
    return { key: "out", t: S.t, pose: S.out, mode: "out", tone: st === "live" ? "live" : "warn", feedback: fb,
      label: `${where} OUTPUT · ${what}`, sub: S.game_name ? `From ${S.game_name}` : "" };
  }
  if (S.fresh) return { key: "preview", t: S.t, pose: S.target || ZERO, mode: "preview", tone: "preview", feedback: fb,
    label: "PREVIEW · RIG NOT ARMED", sub: S.game === "test" ? "Test motion" : S.game_name ? `What ${S.game_name} would do` : "" };
  if (S.game) return { key: "nosig", t: S.t, pose: ZERO, mode: "nosig", tone: "idle", feedback: fb,
    label: "NO SIGNAL · NEUTRAL", sub: `${S.game_name || "The game"} is running but not sending` };
  return { key: "idle", t: S.t, pose: ZERO, mode: "idle", tone: "idle", feedback: fb,
    label: S.rig.connected ? "IDLE · WAITING FOR A GAME" : "NOT CONNECTED · NEUTRAL", sub: "" };
}
let hoverAxis = null;
const liveG = () => (S && S.fresh && S.sample && S.game !== "test" ? { lon: S.sample.surge_g, lat: S.sample.sway_g } : null);
function drawRig(id, draft) {
  const v = rigView(id);
  if (!v || !RIGDATA || !S) return;
  v.setRig(rigCfg(draft));
  const f = vizFrame();
  const axes = S.rig.axes || AXES;
  f.highlight = id === "rigCanvas" ? hoverAxis : id === "wizCanvas" ? (S.test && S.test.axis) || (demo.on && demo.axis !== "all" ? demo.axis : null) : (testAxis !== "all" ? testAxis : null);
  f.g = liveG();
  if (f.highlight && !axes.includes(f.highlight)) f.highlight = null;
  v.setFrame(f);
  v.draw();
}
/* Screen preview: sweeps an axis on screen only. Finite, cancelled by anything real. */
const demo = {
  on: false,
  start(axis, amp, period) {
    Object.assign(this, { on: true, axis, amp, period, t0: performance.now() / 1000, cycles: 3,
      game: S.game, test: !!S.test, replay: !!S.replay, state: S.safety.state, page });
  },
  left() { return this.cycles * this.period - (performance.now() / 1000 - this.t0); },
  pose() {
    const t = performance.now() / 1000 - this.t0, v = this.amp * Math.sin(2 * Math.PI * t / this.period), p = { ...ZERO };
    for (const a of AXES) if (this.axis === "all" || this.axis === a) p[a] = (S.rig.axes || AXES).includes(a) ? v : 0;
    return p;
  },
  check() {      // stop on anything real: data, a test, a replay, a state change, a lost stream, leaving the page
    if (!this.on) return;
    const why = this.left() <= 0 ? "" : (S.fresh && S.game !== "test") ? "Live data arrived" : (!!S.test !== this.test || S.test) ? "Test motion is running"
      : !!S.replay !== this.replay ? "A replay started" : S.safety.state !== this.state ? "The rig state changed" : !stream.ok ? "Lost the connection"
      : page !== this.page ? "" : null;
    if (why !== null) { this.on = false; if (why) toast("Screen preview stopped: " + why.toLowerCase() + ".", "info", 3000); syncDemoBtn(); }
  },
};
function syncDemoBtn() { const b = $("#demoBtn"); if (b) b.textContent = demo.on ? "Stop screen preview" : "Preview on screen only"; }

let axesKind = null;
function applyRigAxes() {   // hide the axes this rig can't move
  axesKind = S.rig.kind;
  const axes = S.rig.axes || AXES;
  $$("#axisTabs button").forEach(b => b.classList.toggle("hidden", !axes.includes(b.dataset.a)));
  $$("#testAxis button").forEach(b => b.classList.toggle("hidden", b.dataset.a !== "all" && !axes.includes(b.dataset.a)));
  if (!axes.includes(tuneAxis)) { tuneAxis = "pitch"; if (PROFILE) renderAxis(); }
  if (testAxis !== "all" && !axes.includes(testAxis)) {
    testAxis = "pitch"; $$("#testAxis button").forEach(b => b.classList.toggle("on", b.dataset.a === "pitch"));
  }
}
function frame() {
  if (S && S.rig.kind !== axesKind && $("#axisTabs button")) applyRigAxes();
  if (S) {
    demo.check();
    if (page === "drive") {
      drawRig("rigCanvas"); renderActuators(); renderMeters(); drawGG();
      const axes = S.rig.axes || AXES;
      drawScope($("#scopeDrive"), AXES.filter(a => axes.includes(a)).map(a => ({ data: hist.out[a], color: TC.axes[a], width: 1.7 })));
      if (window.Dash) Dash.tick();
    } else if (page === "tune") {
      drawScope($("#scopeTune"), [
        { data: hist.out[tuneAxis], color: TC.axes.pitch, width: 1.4, fill: true },
        { data: hist.inp[tuneAxis], color: TC.input, width: 1.5, dash: [6, 5] },
        { data: hist.pose[tuneAxis], color: TC.axes.surge, width: 2.6, glow: true },
      ], 1.3);
      tuneLive();
    } else if (page === "games") renderGames(false);
    else if (page === "rig") { renderRig(); drawRig("rigCanvas2", rigDraft()); }
    else if (page === "rec") renderRecState();
    else if (page === "settings") renderSettings();
    // the setup wizard's own view, so Show me can be watched without closing the wizard
    if (!$("#wizModal").classList.contains("hidden") && !$("#wizView").classList.contains("hidden")) drawRig("wizCanvas");
  }
  requestAnimationFrame(frame);
}

/* ------------------------------------------------------------------ tune */
const AXIS_FIELDS = {
  common: [["gain", "Strength", 0, 2, 0.01, "pct"], ["smoothing", "Smoothing", 0, 1, 0.01, "pct"],
           ["limit", "Range used", 0, 1, 0.01, "pct"], ["deadband", "Deadband", 0, 0.3, 0.005, "pct"], ["response", "Soft centre", 0, 1, 0.01, "pct"]],
  pitch: [["sustained", "Acceleration feel", 0, 1, 0.01, "pct"], ["onset", "Onset kick", 0, 1, 0.01, "pct"], ["terrain", "Follow pitch angle", 0, 1, 0.01, "pct"]],
  roll: [["sustained", "Cornering feel", 0, 1, 0.01, "pct"], ["onset", "Onset kick", 0, 1, 0.01, "pct"], ["terrain", "Follow roll / bank", 0, 1, 0.01, "pct"]],
  heave: [["bumps", "Bumps and jumps", 0, 1, 0.01, "pct"], ["road", "Road texture", 0, 1, 0.01, "pct"], ["washout", "Return to centre", 0, 1, 0.01, "pct"]],
  surge: [["onset", "Kick", 0, 1, 0.01, "pct"], ["washout", "Return to centre", 0, 1, 0.01, "pct"]],
  sway: [["onset", "Kick", 0, 1, 0.01, "pct"], ["washout", "Return to centre", 0, 1, 0.01, "pct"]],
  yaw: [["onset", "Rotation kick", 0, 1, 0.01, "pct"], ["washout", "Return to centre", 0, 1, 0.01, "pct"]],
};
const AXIS_HELP = {
  pitch: "Pitch tilts the seat forward and back. Acceleration feel holds a tilt while you brake or accelerate, so gravity stands in for the g-force. Onset kick adds a quick jolt when the force changes.",
  roll: "Roll tilts the seat side to side. Cornering feel leans you toward the outside of the corner. For Ace Combat, follow bank makes the seat lean with the aircraft.",
  heave: "Heave moves the whole seat up and down. Bumps comes from vertical acceleration, road texture from suspension movement. Return to centre stops it drifting off neutral.",
  surge: "Surge slides the seat forward and back (6DOF only). It only reacts to changes, then drifts back to centre.",
  sway: "Sway slides the seat side to side (6DOF only).",
  yaw: "Yaw twists the seat (6DOF only). It reacts to the car rotating, for example a slide or a hairpin.",
};
let tuneGame = "ac", tuneAxis = "pitch", PROFILE = null, DEFAULT = null, overallSlider = null, axisSliders = {}, _saveT = null;

function buildTuneHeader() {
  const box = $("#tuneGames"); box.innerHTML = "";
  for (const [k, g] of Object.entries(META.games)) {
    if (k === "test" || k === "replay") continue;
    box.append(el("button", { class: "chip" + (k === tuneGame ? " on" : ""), "data-g": k, onclick: () => loadProfile(k) }, el("i"), gameIcon(k), g.name.replace(/:.*/, "")));
  }
  const seg = $("#presetSeg"); seg.innerHTML = "";
  for (const p of META.presets) seg.append(el("button", { "data-p": p, onclick: () => applyPreset(p) }, p[0].toUpperCase() + p.slice(1)));
  const tabs = $("#axisTabs"); tabs.innerHTML = "";
  for (const a of AXES) tabs.append(el("button", { "data-a": a, onclick: () => { tuneAxis = a; renderAxis(); } }, el("span", { class: "dot" }), AXIS_LABEL[a]));
  axesKind = null;
  overallSlider = new Slider($("#overall"), { min: 0, max: 150, step: 1, unit: "%", def: 100,
    label: "Overall strength", onInput: v => { PROFILE.overall = v / 100; PROFILE.preset = "custom"; saveProfile(); } });
  $("#resetProfile").onclick = async () => {
    PROFILE = await act("reset_profile", tuneGame); renderProfile(); toast("Profile reset to the defaults.", "ok");
  };
}
async function loadProfile(game) {
  tuneGame = game;
  const r = await api("/api/profile?game=" + game);
  PROFILE = r.profile; DEFAULT = r.default; renderProfile();
}
function renderProfile() {
  $$("#tuneGames .chip").forEach(c => c.classList.toggle("on", c.dataset.g === tuneGame));
  $("#tuneTitle").textContent = META.games[tuneGame].name;
  $$("#presetSeg button").forEach(b => b.classList.toggle("on", b.dataset.p === PROFILE.preset));
  overallSlider.set(Math.round(PROFILE.overall * 100));
  renderAxis();
}
function renderAxis() {
  $$("#axisTabs button").forEach(b => { b.classList.toggle("on", b.dataset.a === tuneAxis); b.classList.toggle("disabled", !PROFILE.axes[b.dataset.a].enabled); });
  const box = $("#axisSliders"); box.innerHTML = ""; axisSliders = {};
  const cfg = PROFILE.axes[tuneAxis], def = DEFAULT.axes[tuneAxis];
  const toggles = el("div", { class: "field-row" }, el("label", {}, "Axis"),
    el("div", { class: "inline" },
      el("label", { class: "check" }, el("input", { type: "checkbox", checked: cfg.enabled, onchange: e => { cfg.enabled = e.target.checked; saveProfile(); renderAxis(); } }), "Enabled"),
      el("label", { class: "check" }, el("input", { type: "checkbox", checked: cfg.invert, onchange: e => { cfg.invert = e.target.checked; saveProfile(); } }), "Invert direction")));
  box.append(toggles);
  for (const [key, label, min, max, step] of [...AXIS_FIELDS[tuneAxis], ...AXIS_FIELDS.common]) {
    const node = el("div", { class: "slider" });
    box.append(el("div", { class: "field-row" }, el("label", {}, label), node));
    axisSliders[key] = new Slider(node, { min: min * 100, max: max * 100, step: step * 100, unit: "%", value: cfg[key] * 100, def: def[key] * 100,
      label: `${AXIS_LABEL[tuneAxis]} ${label}`,
      onInput: v => { cfg[key] = +(v / 100).toFixed(4); PROFILE.preset = "custom"; saveProfile(); } });
    axisSliders[key].disable(!cfg.enabled);
  }
  $("#axisHelp").textContent = AXIS_HELP[tuneAxis] + " Double-click a slider to reset it.";
  $("#scopeHint").textContent = AXIS_LABEL[tuneAxis] + ": input vs output";
}
function saveProfile() {
  $$("#presetSeg button").forEach(b => b.classList.toggle("on", b.dataset.p === PROFILE.preset));
  clearTimeout(_saveT);
  _saveT = setTimeout(() => post("/api/profile", { game: tuneGame, profile: PROFILE }).catch(e => toast(e.message, "error")), 150);
}
async function applyPreset(p) {
  PROFILE = await act("preset", { game: tuneGame, preset: p }); renderProfile();
}
function tuneLive() {
  const live = S.profile_game;
  $$("#tuneGames .chip").forEach(c => c.classList.toggle("live", c.dataset.g === live && S.fresh));
}

/* ------------------------------------------------------------------ games */
const GAME_HELP = {
  ac: ["Nothing to set up. Vektor reads Assetto Corsa's shared memory while a session is running.", "Works with Content Manager and Custom Shaders Patch."],
  acc: ["Nothing to set up. Vektor reads ACC's shared memory while you're on track.", "Motion pauses in menus and the pit lane setup screen."],
  dirt2: ["Open <code>Documents\\My Games\\DiRT Rally 2.0\\hardwaresettings\\hardware_settings_config.xml</code>.",
          "Set <code>&lt;udp enabled=\"true\" extradata=\"3\" ip=\"127.0.0.1\" port=\"20777\" delay=\"1\" /&gt;</code>.",
          "Save, then start the game."],
  wrc: ["Start EA SPORTS WRC once so it creates its telemetry folder, then quit it.",
        "Click <b>Set up WRC</b> below. Vektor backs up <code>config.json</code> and adds its own packet next to any others.",
        "Start the game. Data arrives on the WRC port in Settings."],
  f1: ["In F1 25: Settings → Telemetry Settings.", "UDP Telemetry <b>On</b>, IP <code>127.0.0.1</code>, port <code>20777</code>, format <b>2025</b>, send rate <b>60 Hz</b>.",
       "The 2026 season pack uses the same telemetry, so nothing else changes."],
  ace7: ["Ace Combat has no telemetry output, so Vektor turns your stick or pad into motion with a small flight model.",
         "Bank, pitch, g-load and rudder follow your inputs, so motion matches what you ask the plane to do.",
         "If Vektor grabs the wrong controller, pick gamepad or joystick under Settings → Telemetry."],
  ace8: ["Same approach as Ace Combat 7: motion follows your controller.", "Vektor notices the game by its process name. If it doesn't, pick it in the Source list above."],
};
/* hero photo with the game's logo over it (left out where the photo already carries the title) */
function artBand(k, name, cls = "art-band") {
  const sim = (META.sims || []).find(s => s.key === k);
  return el("div", { class: cls },
    el("img", { class: "art-hero", src: artUrl(k, "hero"), alt: "", loading: "lazy", width: 640, height: 206 }),
    sim && sim.titled ? el("span", { class: "sr" }, name) : el("img", { class: "art-logo", src: artUrl(k, "logo"), alt: name, loading: "lazy" }));
}
function renderSims() {
  const box = $("#simCards"); if (!box || box.childElementCount) return;
  const others = (META.sims || []).filter(s => !s.supported);
  for (const grp of META.sim_groups || []) {
    const list = others.filter(s => s.group === grp);
    if (!list.length) continue;
    box.append(el("h4", { class: "sims-group" }, grp),
      el("div", { class: "sim-cards" }, ...list.map(s => el("div", { class: "sim-card", "data-g": s.key, title: s.name },
        artBand(s.key, s.name, "art-band sim-art"),
        el("div", { class: "sim-name" }, el("span", {}, s.name), el("span", { class: "tag" }, "NOT YET"))))));
  }
}
let gamesBuilt = false;
function renderGames(force) {
  const box = $("#gameCards");
  const sel = $("#gameSelect");
  if (!gamesBuilt || force) {
    gamesBuilt = true;
    sel.innerHTML = ""; sel.append(el("option", { value: "auto" }, "Automatic (first game sending data)"));
    for (const [k, g] of Object.entries(META.games)) if (k !== "replay") sel.append(el("option", { value: k }, g.name));
    sel.onchange = () => act("settings", { game: sel.value });
    box.innerHTML = "";
    for (const [k, g] of Object.entries(META.games)) {
      if (k === "test" || k === "replay") continue;
      const card = el("div", { class: "panel card", "data-g": k },
        artBand(k, g.name),
        el("div", { class: "top-row" }, el("div", { class: "title" }, gameIcon(k, "big"), el("div", {}, el("h4", { class: "sr" }, g.name), el("div", { class: "kind" }, g.kind === "aircraft" ? "Flight · controller-driven" : "Racing · telemetry"))),
          el("span", { class: "tag" }, "IDLE")),
        el("ol", { html: GAME_HELP[k].map(x => `<li>${x}</li>`).join("") }),
        el("div", { class: "foot" }, el("span", { class: "rate" }, "—")));
      card.querySelector(".foot").append(el("button", { class: "ghost small-btn", title: "Point Vektor at this game's .exe (used for its icon)",
        onclick: () => pickExe(k) }, "Choose .exe"),
        el("button", { class: "ghost small-btn img-btn", title: "Use your own picture as this game's logo (PNG, JPG, WebP, GIF or ICO)",
          onclick: () => pickIcon(k, customIcons.has(k)) }, "Choose image"));
      if (k === "wrc") {
        const b = el("button", { class: "btn small", onclick: wrcInstall }, "Set up WRC");
        card.querySelector(".foot").append(b);
        api("/api/wrc").then(w => {
          const st = el("span", { class: "badge" }, w.installed ? `Installed on port ${w.port}` : (w.problems[0] || "Not set up"));
          card.querySelector(".foot .rate").after(st);
          if (w.installed) b.textContent = "Repair setup";
        }).catch(() => {});
      }
      box.append(card);
    }
    if (force) $("#simCards").innerHTML = "";
    renderSims();
  }
  for (const card of box.children) card.querySelector(".img-btn").textContent = customIcons.has(card.dataset.g) ? "Remove image" : "Choose image";
  if (!S) return;
  if (document.activeElement !== sel) sel.value = S.selected || "auto";
  for (const card of box.children) {
    const k = card.dataset.g, f = S.sources.feeds[k], tag = card.querySelector(".tag");
    const running = S.sources.running.includes(k);
    tag.className = "tag" + (f?.fresh ? " live" : running ? " run" : "");
    tag.textContent = f?.fresh ? "RECEIVING" : running ? "RUNNING" : "IDLE";
    card.querySelector(".rate").textContent = f ? `${f.rate.toFixed(0)} Hz · ${f.packets} packets${f.errors ? ` · ${f.errors} errors` : ""}` : "—";
  }
}
let customIcons = new Set();
async function loadCustomIcons() {
  try { customIcons = new Set((await api("/api/customicons")).games); } catch (_) {}
}
function refreshIcon(k) {
  iconVer++; delete iconCache[k]; $("#gameChip").dataset.g = "";
  renderGames(true);
  $$("#tuneGames .chip").forEach(c => { const old = c.querySelector(".gicon"); if (old) old.replaceWith(gameIcon(c.dataset.g)); });
  $("#gameChip").dataset.g = "";
}
async function pickIcon(k, remove) {
  try {
    if (remove) {
      await post("/api/pickicon", { game: k, clear: true });
      customIcons.delete(k); refreshIcon(k);
      return toast("Image removed. Vektor goes back to the game's own icon.", "ok");
    }
    toast("A file picker opened. It may be behind this window.", "info", 3000);
    const r = await post("/api/pickicon", { game: k });
    if (!r.result) return;
    customIcons.add(k); refreshIcon(k);
    toast("Logo saved.", "ok");
  } catch (e) { toast(e.message, "error"); }
}
async function pickExe(k) {
  try {
    toast("A file picker opened. It may be behind this window.", "info", 3000);
    const r = await post("/api/pickexe", { game: k });
    if (!r.result) return;
    refreshIcon(k);
    toast("Saved. The icon will show if Windows finds one in that program.", "ok");
  } catch (e) { toast(e.message, "error"); }
}
async function wrcInstall() {
  try { const r = await act("wrc_install", {}); toast("WRC telemetry is set up. Backup saved as " + r.backup.split(/[\\/]/).pop(), "ok", 7000); renderGames(true); }
  catch (_) {}
}

/* ------------------------------------------------------------------ rig */
const CFG_FIELDS = [["length", "Front-to-rear spacing, mm"], ["width", "Left-to-right spacing, mm"], ["travel", "Actuator stroke, mm"], ["margin", "End margin, mm"],
  ["center", "Neutral height, mm"], ["pulses_per_mm", "Pulses per mm"], ["max_velocity", "Max speed, mm/s"], ["max_acceleration", "Max acceleration, mm/s²"],
  ["heave", "Heave range ±mm"], ["roll", "Roll range ±deg"], ["pitch", "Pitch range ±deg"], ["invert", "Direction invert mask (0–15)"]];
const HEX_FIELDS = [["base_radius", "Base joints from centre", 40, 1200, 1, " mm"], ["base_angle", "Base joint angle", 0, 60, 0.1, "°"],
  ["pivot_height", "Base joint height", 0, 800, 1, " mm"], ["arm_length", "Crank arm length", 10, 500, 0.5, " mm", "rotary"],
  ["rod_length", "Rod length", 50, 1500, 1, " mm"], ["top_radius", "Top joints from centre", 30, 1200, 1, " mm"],
  ["top_angle", "Top joint angle", 0, 90, 0.1, "°"], ["rotation", "Turn the hexapod", -180, 180, 1, "°"]];
const ACTS = [["fl", "Front left"], ["fr", "Front right"], ["rl", "Rear left"], ["rr", "Rear right"]];
let rigBuilt = false, knaufSliders = {}, testSl = {}, rateSl = null, hexSl = {}, hexPreset = "cad", actMotor = "top";
let hexType = "rotary", hexArmDir = "out", hexTemplate = "rotary_out", lastTemplate = "rotary_out", hexRows = {};
let testAxis = "pitch", rigFormFilled = false, knaufFilled = false, layoutFilled = false, hexFilled = false, lastRigKind = null;

/* Rig page edits that haven't been applied yet. Saving a rig profile stores what Vektor is using, so Save and
   Save as new first apply any section you changed (the same as pressing its Apply button), then save. */
const RIG_SECTIONS = [
  { id: "layout", panel: "#sfxLayoutPanel", btn: "#actApply", kind: "sfx4", name: "the actuator layout" },
  { id: "cfg", panel: "#sfx4Panel", btn: "#applyCfg", kind: "sfx4", name: "the SFX4 calibration", only: "#sfx4Form, #cfgCalibrated" },
  { id: "hex", panel: "#hexPanel", btn: "#hexApply", kind: "knauf6", name: "the hexapod layout" },
  { id: "knauf", panel: "#knaufPanel", btn: "#knaufApply", kind: "knauf6", name: "the 6DOF output" },
];
const rigDirty = new Set();
function markRigDirty(sec, on) {
  if (on) rigDirty.add(sec.id); else rigDirty.delete(sec.id);
  const b = $(sec.btn);
  if (b) { b.classList.toggle("pending", on); b.title = on ? "You've changed this. Apply it, or Save the rig profile to apply and save." : ""; }
}
function watchRigEdits() {
  for (const sec of RIG_SECTIONS) {
    const panel = $(sec.panel);
    if (!panel) continue;
    const mark = e => {
      if (!e.isTrusted || (e.target && e.target.closest && e.target.closest(sec.btn))) return;
      if (sec.only && !(e.target.closest && e.target.closest(sec.only))) return;
      if (e.type === "click" && !(e.target.closest && e.target.closest(".seg button, .slider, button[data-v]"))) return;
      markRigDirty(sec, true);
    };
    for (const t of ["input", "change", "click", "pointerup", "keyup"]) panel.addEventListener(t, mark, true);
    const btn = $(sec.btn), orig = btn && btn.onclick;
    if (orig) btn.onclick = async (...a) => { const ok = await orig(...a); if (ok) markRigDirty(sec, false); return ok; };
  }
}
function clearRigDirty() { for (const sec of RIG_SECTIONS) markRigDirty(sec, false); }
async function applyPendingRig() {
  const kind = S && S.rig ? S.rig.kind : null;
  const todo = RIG_SECTIONS.filter(sec => rigDirty.has(sec.id) && sec.kind === kind);
  if (!todo.length) return [];
  if (S && S.safety.state !== "off" && todo.some(sec => sec.id === "cfg")) {
    toast("Disarm before saving a new calibration.", "warn"); return null;
  }
  const done = [];
  for (const sec of todo) {
    const ok = await $(sec.btn).onclick();
    if (!ok) { toast(`Fix ${sec.name} first; nothing was saved.`, "error", 6000); return null; }
    done.push(sec.name);
  }
  return done;
}
function savedMsg(head, applied) {
  return applied && applied.length ? `${head} Your changes to ${applied.join(" and ")} were applied first.` : head;
}

function buildRig() {
  const seg = $("#rigSeg");
  for (const [k, n] of Object.entries(META.rigs)) seg.append(el("button", { "data-r": k, onclick: () => act("rig", k).then(() => toast(`Rig type set to ${n}.`, "ok")) }, n));
  // rig profiles
  $("#rigProfLoad").onclick = async () => {
    const name = $("#rigProfSel").value;
    await act("rig_profile_load", name).then(r => { fillProfiles(r); resetRigForms(); clearRigDirty(); }).catch(() => {});
  };
  $("#rigProfSave").onclick = async () => {
    const name = $("#rigProfSel").value;
    const applied = await applyPendingRig();
    if (applied == null) return;
    await act("rig_profile_save", { name, overwrite: true }).then(r => { fillProfiles(r); toast(savedMsg(`Saved to ${name}.`, applied), "ok", 6000); }).catch(() => {});
  };
  $("#rigProfSaveAs").onclick = async () => {
    const name = $("#rigProfName").value.trim();
    if (!name) return toast("Type a name for the new profile first.", "warn");
    const applied = await applyPendingRig();
    if (applied == null) return;
    await act("rig_profile_save", { name }).then(r => { fillProfiles(r); $("#rigProfName").value = ""; toast(savedMsg(`Saved as ${name}.`, applied), "ok", 6000); }).catch(() => {});
  };
  $("#rigProfRename").onclick = async () => {
    const old = $("#rigProfSel").value, name = $("#rigProfName").value.trim();
    if (!name) return toast("Type the new name in the box first.", "warn");
    await act("rig_profile_rename", { old, new: name }).then(r => { fillProfiles(r); $("#rigProfName").value = ""; }).catch(() => {});
  };
  $("#rigProfDelete").onclick = async () => {
    const name = $("#rigProfSel").value;
    if (name === "Default") return toast("The Default profile stays. You can overwrite it with Save.", "warn");
    const b = $("#rigProfDelete");
    if (b.dataset.confirm !== name) {
      b.dataset.confirm = name; b.textContent = `Delete "${name}"?`;
      clearTimeout(b._t); b._t = setTimeout(() => { delete b.dataset.confirm; b.textContent = "Delete"; }, 3000); return;
    }
    clearTimeout(b._t); delete b.dataset.confirm; b.textContent = "Delete";
    await act("rig_profile_delete", name).then(fillProfiles).catch(() => {});
  };
  $("#rigProfSel").addEventListener("change", () => { const b = $("#rigProfDelete"); delete b.dataset.confirm; b.textContent = "Delete"; });
  api("/api/rigprofiles").then(fillProfiles).catch(() => {});

  // SFX4 calibration (length and width come from the actuator layout)
  const form = $("#sfx4Form");
  for (const [k, label] of CFG_FIELDS) form.append(el("label", {}, label, el("input", { type: "number", step: "any", "data-k": k, disabled: k === "length" || k === "width" })));
  $("#applyCfg").onclick = async () => {
    const v = {}, bad = [];
    $$("#sfx4Form input").forEach(i => {
      const x = numberIn(i);
      if (x == null) bad.push(i); else v[i.dataset.k] = x;
    });
    const inv = $('#sfx4Form input[data-k="invert"]');
    if (v.invert != null && !(Number.isInteger(v.invert) && v.invert >= 0 && v.invert <= 15)) bad.push(inv);
    if (bad.length) return formError(bad, bad.includes(inv) && v.invert != null ? "The direction invert mask is a whole number from 0 to 15." : "Fill in every calibration field with a number.");
    v.calibrated = $("#cfgCalibrated").checked;
    try {
      const c = await act("sfx4_config", v);
      if (c) fillCfg(c);
      toast(c && c.saved_offline ? "Calibration saved. It's sent to the controller when you connect." : "Calibration sent. Now set the reference.", "ok", 6000);
      return true;
    } catch (_) { return false; }
  };
  $("#refBtn").onclick = () => act("sfx4_reference", +$("#refHeight").value).then(() => toast("Reference sent.", "ok")).catch(() => {});

  // actuator layout
  const g = $("#actGrid");
  g.append(el("span", { class: "h" }, ""), el("span", { class: "h" }, "Sideways (left +)"), el("span", { class: "h" }, "Forward"));
  for (const [k, n] of ACTS) {
    g.append(el("span", { class: "n" }, n),
      el("input", { type: "number", step: "5", "data-k": k, "data-i": 0, oninput: layoutInput }),
      el("input", { type: "number", step: "5", "data-k": k, "data-i": 1, oninput: layoutInput }));
  }
  $("#actMirror").onchange = layoutInput;
  $("#actApply").onclick = async () => {
    const bad = $$("#actGrid input").filter(i => !i.disabled && numberIn(i) == null);
    if (bad.length) return formError(bad, "Every actuator needs both coordinates, in mm.");
    try {
      const r = await act("sfx4_layout", readLayout());
      toast("Actuator layout saved. Send the calibration to the controller so it uses the new spacing.", "ok", 6000);
      if (r && r.layout && r.layout.cockpit) {
        $$("#sfxFrameForm input").forEach(i => i.value = r.layout.cockpit[i.dataset.k] ?? "");
        Upper.fill($("#sfxUpper"), r.layout.cockpit);
      }
      if (r && r.spacing) { $('#sfx4Form input[data-k="length"]').value = r.spacing.length; $('#sfx4Form input[data-k="width"]').value = r.spacing.width; }
      return true;
    } catch (_) { return false; }
  };

  // hexapod layout
  const hs = $("#hexSliders");
  const toCustom = () => { if (hexTemplate !== "custom") hexTemplate = "custom"; showHexPreset(); };
  for (const [k, label, min, max, step, unit] of HEX_FIELDS) {
    const node = el("div", { class: "slider" });
    const lab = el("label", {}, label);
    hexRows[k] = { row: el("div", { class: "field-row" }, lab, node), lab };
    hs.append(hexRows[k].row);
    hexSl[k] = new Slider(node, { min, max, step, unit, value: min, onInput: toCustom });
  }
  const tsel = $("#hexTemplate");
  for (const [k, t] of Object.entries(META.hex_templates || {})) tsel.append(el("option", { value: k }, t.name));
  tsel.append(el("option", { value: "custom" }, "My own numbers"));
  const loadTemplate = k => {
    const t = META.hex_templates[k];
    if (!t) return;
    hexTemplate = k; lastTemplate = k;
    setHexParams(t.params);
    $$("#cockpitForm input").forEach(i => i.value = t.cockpit[i.dataset.k] ?? "");
  };
  tsel.onchange = () => { if (tsel.value === "custom") { hexTemplate = "custom"; showHexPreset(); } else loadTemplate(tsel.value); };
  $("#hexDefaults").onclick = () => { loadTemplate(hexTemplate !== "custom" ? hexTemplate : lastTemplate); toast("Typical numbers loaded. Press Apply layout to keep them.", "info"); };
  $$("#hexType button").forEach(b => b.onclick = () => { hexType = b.dataset.v; toCustom(); showHexPreset(); });
  $$("#hexArmDir button").forEach(b => b.onclick = () => {
    if (b.dataset.v === hexArmDir) return;
    flipArms(b.dataset.v); toCustom(); showHexPreset();
  });
  $$("#hexPreset button").forEach(b => b.onclick = () => { hexPreset = b.dataset.v; showHexPreset(); });
  Upper.build($("#hexUpper"), $("#cockpitForm"), "knauf6");
  Upper.build($("#sfxUpper"), $("#sfxFrameForm"), "sfx4");
  $("#hexApply").onclick = async () => {
    const bad = $$("#cockpitForm input").filter(i => numberIn(i) == null);
    if (bad.length) return formError(bad, "Fill in all four cockpit sizes, in mm.");
    const asked = readCockpit();
    try {
      const lay = await act("hex_layout", { preset: hexPreset, template: hexTemplate, params: readHexParams(), parts: readHexParts(), cockpit: { ...asked, ...Upper.read($("#hexUpper")) } });
      fillHexParts(lay.parts);
      $("#hexEnvNote").textContent = lay.reach_text || "";
      $("#hexErr").textContent = "";
      const changed = Object.keys(asked).filter(k => Math.abs(asked[k] - lay.cockpit[k]) > 1e-6 && !(lay.cockpit.mount === "com" && (k === "forward" || k === "side")));
      $$("#cockpitForm input").forEach(i => i.value = lay.cockpit[i.dataset.k]);
      Upper.fill($("#hexUpper"), lay.cockpit);
      if (changed.length) toast(`Kept within limits: ${changed.map(k => `${k} ${lay.cockpit[k]} mm`).join(", ")}.`, "warn", 6000);
      else toast("Hexapod layout updated.", "ok");
      return true;
    } catch (e) { $("#hexErr").textContent = e.message; return false; }
  };

  $("#refreshPorts").onclick = refreshPorts;
  $("#connectBtn").onclick = () => {
    if (S.rig.connected) act("disconnect");
    else act("connect", $("#portSelect").value).catch(() => {});
  };
  $("#autoConnect").onchange = e => act("settings", { auto_connect: e.target.checked });
  // 6DOF output
  const use = $("#knaufUse");
  const ranges = { surge: 8, sway: 8, heave: 7, pitch: 30, roll: 30, yaw: 30 };
  for (const a of AXES) {
    const node = el("div", { class: "slider" });
    const inv = el("input", { type: "checkbox", "data-a": a });
    use.append(el("div", { class: "field-row" }, el("label", {}, AXIS_LABEL[a] + " full scale", el("span", { class: "sub" }, el("label", { class: "check" }, inv, "invert"))), node));
    knaufSliders[a] = { s: new Slider(node, { min: 0, max: ranges[a], step: a.match(/pitch|roll|yaw/) ? 0.5 : 0.1, unit: a.match(/pitch|roll|yaw/) ? "°" : " cm", value: ranges[a] / 2 }), inv };
  }
  rateSl = new Slider($("#knaufRate"), { min: 20, max: 250, step: 5, unit: " Hz", value: 100, def: 100 });
  const ord = $("#knaufOrder");
  for (let i = 0; i < 6; i++) { const s = el("select", { "data-i": i }); AXES.forEach(a => s.append(el("option", { value: a }, `${i + 1}: ${AXIS_LABEL[a]}`))); ord.append(s); }
  $("#knaufApply").onclick = async () => {
    const order = $$("#knaufOrder select").map(s => s.value);
    if (new Set(order).size !== 6) return toast("Each lane needs a different axis.", "error");
    const v = { order, rate_hz: rateSl.v, use: {}, invert: {} };
    for (const a of AXES) { v.use[a] = knaufSliders[a].s.v; v.invert[a] = knaufSliders[a].inv.checked; }
    try {
      const st = await act("knauf6", v);
      toast(`6DOF output updated. Vektor sends at most about 100 frames a second${v.rate_hz > 100 ? ", so " + v.rate_hz + " Hz is a request, not a guarantee" : ""}.`, "ok", 6000);
      if (st && st.order) fillKnauf(st);
      return true;
    } catch (_) { return false; }
  };
  // test motion
  const ts = $("#testAxis");
  for (const a of ["pitch", "roll", "heave", "surge", "sway", "yaw", "all"]) ts.append(el("button", { "data-a": a, onclick: () => { testAxis = a; $$("#testAxis button").forEach(b => b.classList.toggle("on", b.dataset.a === a)); } }, a === "all" ? "All" : AXIS_LABEL[a]));
  testSl.amp = new Slider($("#testAmp"), { min: 5, max: 100, step: 1, unit: "%", value: 40, def: 40 });
  testSl.per = new Slider($("#testPeriod"), { min: 1, max: 10, step: 0.5, unit: " s", value: 4, def: 4 });
  $("#testAxis button").classList.add("on");
  $("#stopTestTop").onclick = () => act("test_signal", { on: false });
  $("#demoBtn").onclick = () => {
    if (demo.on) { demo.on = false; syncDemoBtn(); return; }
    if (S.fresh && S.game !== "test") return toast("Live data is coming in, so the view already shows it.", "info");
    if (S.test) return toast("Test motion is running. Stop it first, or watch it in the view.", "info");
    demo.start(testAxis, testSl.amp.v / 100, testSl.per.v); syncDemoBtn();
  };
  $("#testBtn").onclick = () => {
    const pending = { axis: testAxis, amplitude: testSl.amp.v / 100, period: testSl.per.v };
    if (S.test && !sameTest(S.test, pending)) return act("test_signal", { on: true, ...pending });   // restart with the new choice
    act("test_signal", { on: !S.test, ...pending });
  };
}
function rigDraft() {   // preview layout edits before they're applied
  const d = {};
  if (layoutFilled && S.rig.kind === "sfx4") { const L = readLayout(); if (Object.values(L.positions).every(p => p.every(isFinite))) d.sfx = L; }
  if (hexFilled && S.rig.kind !== "sfx4") {
    d.hex = { preset: hexPreset, params: readHexParams(), cockpit: { ...(S.hex_layout && S.hex_layout.cockpit), ...readCockpit() } };
  }
  return d;
}
function numberIn(i) {
  const t = String(i.value).trim();
  if (t === "") return null;
  const x = Number(t);
  return Number.isFinite(x) ? x : null;
}
function formError(inputs, msg) {
  inputs.forEach(i => { i.classList.add("bad"); i.addEventListener("input", () => i.classList.remove("bad"), { once: true }); });
  if (inputs[0]) inputs[0].focus();
  toast(msg, "error");
}
function sameTest(a, b) {
  return a.axis === b.axis && Math.abs(a.amplitude - b.amplitude) < 1e-6 && Math.abs(a.period - b.period) < 1e-6;
}
function fillCfg(c) {
  $$("#sfx4Form input").forEach(i => { if (c[i.dataset.k] != null) i.value = c[i.dataset.k]; });
  $("#cfgCalibrated").checked = !!c.calibrated;
}
function fillKnauf(r) {
  for (const a of AXES) { knaufSliders[a].s.set(r.use[a]); knaufSliders[a].inv.checked = !!r.invert[a]; }
  $$("#knaufOrder select").forEach((s, i) => s.value = r.order[i]);
  rateSl.set(r.rate_hz);
}
/* Upper rig: how it's placed on the platform and its centre of mass. "On its centre of mass" puts the
   platform's centre right under it; "As in my model" keeps an imported model's placement until you edit it. */
const Upper = {
  build(box, posForm, kind) {
    box.innerHTML = "";
    const seg = el("div", { class: "seg small", "data-role": "mount" },
      el("button", { "data-v": "model", title: "Where the imported model puts it" }, "As in my model"),
      el("button", { "data-v": "manual" }, "As entered"),
      el("button", { "data-v": "com", title: "Put the platform's centre right under the centre of mass" }, "On its centre of mass"));
    const field = (k, label) => el("label", {}, label, el("input", { type: "number", step: "5", "data-k": k, placeholder: "unknown" }));
    box.append(el("div", { class: "field-row" }, el("label", {}, "Place the upper rig"), seg),
      el("div", { class: "form com-form" }, field("com_forward", "Centre of mass ahead of the upper rig's centre"),
        field("com_side", "Centre of mass left of its centre"), field("com_height", "Centre of mass above the bottom of its frame")),
      el("p", { class: "note balance", "data-role": "balance" }),
      el("div", { class: "field-row hidden", "data-role": "mrow" }, el("label", {}, "Upper rig drawn from"),
        el("div", { class: "inline" }, el("span", { class: "note", "data-role": "mname" }),
          el("button", { class: "ghost", "data-role": "mdrop", title: "Draw Vektor's standard upper rig instead, sized by the numbers above" }, "Use the standard one"))));
    box._st = { mount: "manual", model: false, posForm, kind, mref: null, mname: "" };
    box.querySelector("[data-role=mdrop]").onclick = () => {
      box._st.mref = null; Upper.sync(box);
      toast("Press Apply layout to keep it. The imported model stays in your Garage's other rigs that use it.", "info", 6000);
      box.dispatchEvent(new Event("input", { bubbles: true }));
    };
    seg.querySelectorAll("button").forEach(b => b.onclick = () => { box._st.mount = b.dataset.v; Upper.sync(box); });
    box.querySelectorAll(".com-form input").forEach(i => i.oninput = () => Upper.sync(box));
    posForm.querySelectorAll('input[data-k="forward"], input[data-k="side"]').forEach(i => i.addEventListener("input", () => {
      if (box._st.mount === "model") { box._st.mount = "manual"; Upper.sync(box); }        // editing a model placement makes it yours
      else Upper.sync(box);
    }));
  },
  fill(box, ck) {
    ck = ck || {};
    box._st.model = ck.mount === "model" || ck.com_from === "model";
    box._st.mount = ck.mount || "manual";
    box._st.mref = ck.model || null; box._st.mname = ck.model_name || "";
    box.querySelectorAll(".com-form input").forEach(i => i.value = ck[i.dataset.k] ?? "");
    Upper.sync(box);
  },
  read(box) {
    const out = { mount: box._st.mount, model: box._st.mref };
    box.querySelectorAll(".com-form input").forEach(i => { const v = parseFloat(i.value); out[i.dataset.k] = isFinite(v) ? v : null; });
    return out;
  },
  sync(box) {
    const st = box._st, c = Upper.read(box), pf = st.posForm;
    box.querySelector("[data-role=mrow]").classList.toggle("hidden", !st.mref);
    box.querySelector("[data-role=mname]").textContent = st.mref ? (st.mname || "an imported model") : "";
    const mb = box.querySelector('[data-v="model"]');
    mb.classList.toggle("hidden", !st.model);
    if (st.mount === "model" && !st.model) st.mount = "manual";
    box.querySelectorAll("[data-role=mount] button").forEach(b => b.classList.toggle("on", b.dataset.v === st.mount));
    const fwd = pf.querySelector('input[data-k="forward"]'), side = pf.querySelector('input[data-k="side"]');
    const known = c.com_forward != null && c.com_side != null;
    if (st.mount === "com" && known) { fwd.value = -c.com_forward; side.value = -c.com_side; }
    fwd.disabled = side.disabled = st.mount === "com";
    const note = box.querySelector("[data-role=balance]");
    if (st.mount === "com" && !known) { note.textContent = "Enter the centre of mass (ahead and left) to place the upper rig on it."; return; }
    if (!known) { note.textContent = "Leave the centre of mass blank if you don't know it. With it, Vektor can centre the upper rig over the platform and show the balance."; return; }
    const ahead = (+fwd.value || 0) + c.com_forward, left = (+side.value || 0) + c.com_side;
    const where = (v, a, b) => Math.abs(v) < 0.5 ? "" : `${Math.abs(v).toFixed(0)} mm ${v > 0 ? a : b}`;
    const off = [where(ahead, "ahead of", "behind"), where(left, "left of", "right of")].filter(Boolean);
    let text = off.length ? `The centre of mass sits ${off.join(" and ")} the platform's centre.` : "The centre of mass sits right over the platform's centre.";
    if (st.kind === "sfx4" && S.sfx4_spacing && S.sfx4_spacing.length > 0) {
      const front = Math.max(0, Math.min(100, 50 + 100 * ahead / S.sfx4_spacing.length));
      const lft = Math.max(0, Math.min(100, 50 + 100 * left / S.sfx4_spacing.width));
      text += ` About ${front.toFixed(0)} % of the weight is on the front actuators and ${lft.toFixed(0)} % on the left ones.`;
    }
    note.textContent = text;
  },
};
function readCockpit() {
  const c = {};
  $$("#cockpitForm input").forEach(i => { const v = parseFloat(i.value); if (isFinite(v)) c[i.dataset.k] = v; });
  return c;
}
function fillProfiles(r) {
  if (page === "garage" && window.Garage) Garage.refresh();
  if (!r) return;
  const sel = $("#rigProfSel"); sel.innerHTML = "";
  for (const n of r.names) sel.append(el("option", { value: n }, n + (n === r.current ? "  (in use)" : "")));
  sel.value = r.current;
}
function resetRigForms() { rigFormFilled = knaufFilled = layoutFilled = hexFilled = false; if (typeof clearRigDirty === "function") clearRigDirty(); }
function readLayout() {
  const positions = {};
  for (const [k] of ACTS) positions[k] = [0, 1].map(i => +$(`#actGrid input[data-k="${k}"][data-i="${i}"]`).value);
  const L = S.sfx4_layout || {};
  const out = { positions, mirror: $("#actMirror").checked, mount_height: L.mount_height, casing_length: L.casing_length, motor_on_top: L.motor_on_top };
  const foot = parseFloat($("#actFoot").value);
  if (isFinite(foot)) out.foot_angle = foot;
  const fr = {};
  $$("#sfxFrameForm input").forEach(i => { const v = parseFloat(i.value); if (isFinite(v)) fr[i.dataset.k] = v; });
  const up = $("#sfxUpper")._st ? Upper.read($("#sfxUpper")) : null;
  if (Object.keys(fr).length || (up && (up.com_forward != null || up.mount !== "manual"))) out.cockpit = { ...(L.cockpit || {}), ...fr, ...(up || {}) };
  return out;
}
function layoutInput() {
  const mirror = $("#actMirror").checked;
  const get = (k, i) => $(`#actGrid input[data-k="${k}"][data-i="${i}"]`);
  if (mirror) {
    get("fr", 0).value = -get("fl", 0).value; get("fr", 1).value = get("fl", 1).value;
    get("rr", 0).value = -get("rl", 0).value; get("rr", 1).value = get("rl", 1).value;
  }
  ["fr", "rr"].forEach(k => [0, 1].forEach(i => get(k, i).disabled = mirror));
  showSpacing(readLayout());
}
function showSpacing(L) {
  const p = L.positions, zf = (p.fl[1] + p.fr[1]) / 2, zr = (p.rl[1] + p.rr[1]) / 2;
  const w = ((p.fl[0] - p.fr[0]) + (p.rl[0] - p.rr[0])) / 2;
  const off = Math.max(Math.abs(p.fl[1] - p.fr[1]), Math.abs(p.rl[1] - p.rr[1]), Math.abs((p.fl[0] - p.fr[0]) - (p.rl[0] - p.rr[0])),
    Math.abs((p.fl[0] + p.fr[0]) - (p.rl[0] + p.rr[0])));
  $("#actSpacing").innerHTML = `Front-to-rear ${(zf - zr).toFixed(0)} mm · left-to-right ${w.toFixed(0)} mm` +
    (off > 2 ? `<span class="warn">These four points are ${off.toFixed(0)} mm off a rectangle. The SFX4 firmware uses one length and one width, so motion would only be approximate.</span>` : "");
}
/* Turn the crank arms round without moving their tips: each motor slides sideways by twice the
   arm length, so the rods and the top stay put and the arms never cross. */
function flipArms(dir) {
  const r = hexSl.base_radius.v, b = hexSl.base_angle.v * Math.PI / 180, arm = hexSl.arm_length.v;
  const sOld = hexArmDir === "out" ? 1 : -1, sNew = dir === "out" ? 1 : -1;
  const side = r * Math.sin(b), fwd = r * Math.cos(b), tip = side + sOld * arm;
  let ns = tip - sNew * arm;
  if (sNew < 0) ns = Math.max(ns, arm * 1.15);          // arms in: keep the tips on their own side
  else ns = Math.max(ns, arm * 0.15);                   // arms out: motors can't pass the centre line
  hexSl.base_radius.set(Math.hypot(ns, fwd));
  hexSl.base_angle.set(Math.atan2(ns, fwd) * 180 / Math.PI);
  hexArmDir = dir;
}
function hexProblem(p) {
  if (p.type === "rotary" && p.arm_dir === "in" && p.base_radius * Math.sin(p.base_angle * Math.PI / 180) <= p.arm_length)
    return "The crank arms cross over each other. Spread the pair further apart or use shorter arms.";
  return "";
}
function readHexParts() {
  const f = k => $(`#hexPartsForm [data-k="${k}"]`), num = k => { const v = parseFloat(f(k).value); return isFinite(v) ? v : undefined; };
  const out = { lower: { type: f("lower_type").value, angle: num("lower_angle") }, upper: { type: f("upper_type").value, angle: num("upper_angle") } };
  for (const k of ["leg_d", "arm_w", "stroke", "clearance"]) if (num(k) !== undefined) out[k] = num(k);
  return out;
}
function fillHexParts(p) {
  if (!p) return;
  const f = k => $(`#hexPartsForm [data-k="${k}"]`);
  f("lower_type").value = p.lower.type; f("lower_angle").value = p.lower.angle;
  f("upper_type").value = p.upper.type; f("upper_angle").value = p.upper.angle;
  for (const k of ["leg_d", "arm_w", "stroke", "clearance"]) f(k).value = p[k];
}
function hexIsLinear() {
  if (hexPreset === "custom") return hexType === "linear";
  if (hexPreset === "imported") return !((S.hex_layout || {}).legs || []).every(L => L.rotary);
  return false;
}
function readHexParams() {
  const p = { type: hexType, arm_dir: hexArmDir };
  for (const [k] of HEX_FIELDS) p[k] = hexSl[k].v;
  return p;
}
function setHexParams(p) {
  for (const [k] of HEX_FIELDS) if (p[k] != null) hexSl[k].set(p[k]);
  hexType = p.type || "rotary"; hexArmDir = p.arm_dir || "out";
  showHexPreset();
}
function showHexPreset() {
  if ($("#hexErr")) $("#hexErr").textContent = hexPreset === "custom" ? hexProblem(readHexParams()) : "";
  $$("#hexPreset button").forEach(b => b.classList.toggle("on", b.dataset.v === hexPreset));
  $("#hexCustom").classList.toggle("hidden", hexPreset !== "custom");
  $$("#hexType button").forEach(b => b.classList.toggle("on", b.dataset.v === hexType));
  $$("#hexArmDir button").forEach(b => b.classList.toggle("on", b.dataset.v === hexArmDir));
  const rotary = hexType === "rotary";
  $("#hexArmRow").classList.toggle("hidden", !rotary);
  for (const [k, , , , , , only] of HEX_FIELDS) hexRows[k].row.classList.toggle("hidden", only === "rotary" && !rotary);
  hexRows.rod_length.lab.textContent = rotary ? "Rod length" : "Leg length at mid stroke";
  const lin = hexIsLinear();
  $("#hexStroke").classList.toggle("hidden", !lin);
  $("#hexArmW").classList.toggle("hidden", lin);
  $("#hexLegD").firstChild.textContent = lin ? "Actuator diameter, mm" : "Rod diameter, mm";
  hexRows.pivot_height.lab.textContent = rotary ? "Motor shaft height" : "Base joint height";
  $("#hexTemplate").value = hexTemplate;
  if (hexTemplate !== "custom") lastTemplate = hexTemplate;
  const t = META.hex_templates?.[lastTemplate];
  $("#hexTplNote").textContent = hexTemplate === "custom"
    ? (t ? `Your own numbers. Load defaults goes back to "${t.name}".` : "Your own numbers.")
    : (t ? t.note : "");
}
async function refreshPorts() {
  try {
    const r = await api("/api/ports"); const sel = $("#portSelect"); const cur = sel.value || S?.settings.port;
    sel.innerHTML = ""; for (const p of r.ports) sel.append(el("option", { value: p }, p));
    sel.append(el("option", { value: r.sim }, "Simulator (no hardware)"));
    if (cur && [...sel.options].some(o => o.value === cur)) sel.value = cur;
    $("#portNote").textContent = r.ports.length ? "" : "No serial ports found. Plug the ESP32 in by USB and press Refresh. Until then only the simulator is listed.";
  } catch (e) { toast(e.message, "error"); }
}
function renderRig() {
  const r = S.rig;
  if (r.kind !== lastRigKind) { lastRigKind = r.kind; resetRigForms(); }
  $$("#rigSeg button").forEach(b => b.classList.toggle("on", b.dataset.r === r.kind));
  const sfx = r.kind === "sfx4";
  $("#sfx4Panel").classList.toggle("hidden", !sfx);
  $("#sfxLayoutPanel").classList.toggle("hidden", !sfx);
  $("#knaufPanel").classList.toggle("hidden", sfx);
  $("#hexPanel").classList.toggle("hidden", sfx);
  $("#simBanner").classList.toggle("hidden", !(r.connected && r.port === "SIM"));
  $("#connectBtn").textContent = r.connected ? "Disconnect" : "Connect";
  $("#rigMsg").textContent = r.message || "";
  if (document.activeElement !== $("#autoConnect")) $("#autoConnect").checked = !!S.settings.auto_connect;
  const kv = [["Type", r.title], ["Port", r.port ? (r.port === "SIM" ? "Simulator" : r.port) : "—"], ["Armed", r.armed ? "yes" : "no"], ["Stream rate", r.rate_hz + " Hz"]];
  if (sfx) {
    kv.push(["Firmware", r.firmware || "—"], ["Calibrated", r.configured ? "yes" : "no"], ["Referenced", r.referenced ? "yes" : "no"]);
    if (r.device) kv.push(["Actuators", r.device.positions.map(x => x.toFixed(1)).join(" / ") + " mm"], ["Rejected frames", r.device.rejected], ["Controller says", r.device.reason]);
    if (!rigFormFilled && r.config) {
      rigFormFilled = true;
      fillCfg(r.config);
      $("#sfx4Form input[data-k=length]").value = S.sfx4_spacing.length;
      $("#sfx4Form input[data-k=width]").value = S.sfx4_spacing.width;
    }
    if (!layoutFilled && S.sfx4_layout) {
      layoutFilled = true;
      const L = S.sfx4_layout;
      for (const [k] of ACTS) [0, 1].forEach(i => $(`#actGrid input[data-k="${k}"][data-i="${i}"]`).value = L.positions[k][i]);
      $("#actMirror").checked = !!L.mirror;
      $("#actFoot").value = L.foot_angle ?? 15;
      const span = (L.positions.fl[1] + L.positions.fr[1]) / 2 - (L.positions.rl[1] + L.positions.rr[1]) / 2;
      const ck = L.cockpit || { length: Math.round(Math.abs(span) + 470), forward: 95, side: 0 };
      $$("#sfxFrameForm input").forEach(i => i.value = ck[i.dataset.k] ?? "");
      Upper.fill($("#sfxUpper"), L.cockpit);
      layoutInput();
    }
  } else {
    kv.push(["Last line", r.last_line || "—"]);
    if (!knaufFilled) {
      knaufFilled = true;
      fillKnauf(r);
    }
    if (!hexFilled && S.hex_layout) {
      hexFilled = true;
      hexPreset = S.hex_layout.preset;
      hexTemplate = S.hex_layout.template || "custom";
      setHexParams(S.hex_layout.params);
      const ck = S.hex_layout.cockpit || {};
      $$("#cockpitForm input").forEach(i => i.value = ck[i.dataset.k] ?? "");
      Upper.fill($("#hexUpper"), ck);
      fillHexParts(S.hex_layout.parts);
      showHexPreset();
    }
    $("#knaufLine").textContent = "Firmware maps 0–4094 to ±8 / ±8 / ±7 cm and ±30°.";
  }
  $("#rigKv").innerHTML = kv.map(([k, v]) => `<span class="k">${k}</span><span class="v">${String(v).replace(/</g, "&lt;")}</span>`).join("");
  $("#rigLog").textContent = (r.log || []).join("\n");
  const pend = { axis: testAxis, amplitude: testSl.amp.v / 100, period: testSl.per.v };
  $("#testBtn").textContent = !S.test ? "Start test" : sameTest(S.test, pend) ? "Stop test" : "Restart with these settings";
  $("#testNow").textContent = S.test
    ? `Running: ${S.test.axis === "all" ? "all axes" : AXIS_LABEL[S.test.axis]}, ${Math.round(S.test.amplitude * 100)}%, ${S.test.period} s period`
    : "Not running";
}

/* ------------------------------------------------------------------ recordings */
let recCache = [];
$("#demoLapBtn").addEventListener("click", async () => {
  try { const r = await post("/api/demo_lap", {}); toast(`Added "${r.result}". It's made up, for trying things without a game.`, "ok", 6000); loadRecordings(); }
  catch (e) { toast(e.message, "error"); }
});
async function loadRecordings() {
  try { recCache = (await api("/api/recordings")).recordings; } catch (_) { recCache = []; }
  const box = $("#recList"); box.innerHTML = "";
  if (!recCache.length) { box.append(el("div", { class: "empty" }, "No recordings yet. Press Record while you drive.")); return; }
  for (const r of recCache) {
    box.append(el("div", { class: "row", "data-n": r.name },
      el("span", { class: "name" }, r.name), el("span", { class: "meta" }, (r.bytes / 1024).toFixed(0) + " KB · " + new Date(r.modified * 1000).toLocaleString()),
      el("button", { class: "ghost play", onclick: () => replay(r.name) }, "Replay"),
      el("button", { class: "ghost", title: "Run this recording through two styles and compare them", onclick: () => window.VTools && VTools.openGhost(r) }, "Compare styles"),
      el("button", { class: "ghost", onclick: async () => {
        try {
          if (S && S.replay && S.replay.name === r.name) await act("replay", null);
          await act("delete_recording", r.name);
        } catch (_) {}
        loadRecordings();
      } }, "Delete")));
  }
}
async function replay(name) {
  try {
    if (S.replay && S.replay.name === name) { await act("replay", null); return; }
    const r = await act("replay", { name, speed: 1 });
    if (!r) return toast("That recording couldn't be started.", "error");
    toast(`Replaying ${Math.round(r.duration)} s of ${META.games[r.game]?.name || "telemetry"}.`, "ok");
  } catch (_) { /* act() already showed the reason */ }
}
$("#recBtn").onclick = async () => {
  try {
    if (S.record.active) { await act("record", false); toast("Recording saved.", "ok"); loadRecordings(); }
    else await act("record", true);
  } catch (_) {}
};
function renderRecState() {
  const b = $("#recBtn"); b.classList.toggle("on", S.record.active);
  b.lastElementChild.textContent = S.record.active ? `Stop · ${S.record.seconds.toFixed(0)} s` : "Record";
  $$("#recList .row").forEach(r => {
    const on = S.replay && S.replay.name === r.dataset.n;
    r.classList.toggle("playing", !!on); r.querySelector(".play").textContent = on ? `Stop (${Math.round(S.replay.progress * 100)}%)` : "Replay";
  });
}

/* ------------------------------------------------------------------ themes */
let THEMES = null;
async function buildThemes() {
  try { THEMES = await api("themes.json"); } catch (_) { return; }
  const box = $("#themeGallery"); box.innerHTML = "";
  const groups = [...new Set(THEMES.themes.map(t => t.group))];
  for (const gname of groups) {
    const row = el("div", { class: "theme-group" }, el("h4", {}, gname));
    const grid = el("div", { class: "theme-grid" });
    for (const t of THEMES.themes.filter(x => x.group === gname)) {
      const c = t.colors;
      grid.append(el("button", { type: "button", class: "theme-card", role: "radio", "data-id": t.id, "aria-label": t.name, title: t.name,
        onclick: () => setTheme(t.id) },
        el("span", { class: "tc-prev", style: `background:${c.bg};border-color:${c.line2}` },
          el("span", { class: "tc-panel", style: `background:${c.panel2};color:${c.text}` }, "Aa",
            el("span", { class: "tc-acc", style: `background:${c.acc}` }), el("span", { class: "tc-acc2", style: `background:${c.acc2}` })),
          el("span", { class: "tc-stripe", style: `background:${t.stripe}` })),
        el("span", { class: "tc-name" }, t.name)));
    }
    row.append(grid); box.append(row);
  }
  box.addEventListener("keydown", e => {        // arrow keys move through the themes like a radio group
    const cards = $$(".theme-card", box), i = cards.indexOf(document.activeElement);
    if (i < 0) return;
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (e.key === "Home" || e.key === "End" || step) {
      e.preventDefault();
      const n = e.key === "Home" ? 0 : e.key === "End" ? cards.length - 1 : (i + step + cards.length) % cards.length;
      cards[n].focus(); setTheme(cards[n].dataset.id);
    }
  });
  $("#themeReset").onclick = () => setTheme(THEMES.default || "vektor");
  syncThemeCards();
}
function syncThemeCards() {
  const cur = document.documentElement.dataset.theme;
  $$("#themeGallery .theme-card").forEach(b => { const on = b.dataset.id === cur; b.setAttribute("aria-checked", on); b.tabIndex = on ? 0 : -1; b.classList.toggle("on", on); });
}
let _themeT;
function setTheme(id) {
  if (!THEMES || !THEMES.themes.some(t => t.id === id)) id = "vektor";
  document.documentElement.dataset.theme = id;
  readThemeColors(); syncThemeCards();
  clearTimeout(_themeT);
  _themeT = setTimeout(() => post("/api/theme", { id }).catch(e => toast(e.message, "error")), 150);   // display only
}

/* ------------------------------------------------------------------ settings */
let setSl = {}, settingsFilled = false;
function buildSettings() {
  const save = (k, scale = 1) => v => { clearTimeout(save[k]); save[k] = setTimeout(() => act("settings", { [k]: v * scale }, true).catch(() => {}), 120); };
  setSl.ramp = new Slider($("#setRamp"), { min: 0.3, max: 5, step: 0.1, unit: " s", def: 1.5, onInput: save("ramp_s") });
  setSl.speed = new Slider($("#setSpeed"), { min: 0.3, max: 10, step: 0.1, unit: "×/s", def: 3, onInput: save("max_speed") });
  setSl.park = new Slider($("#setPark"), { min: 0.1, max: 3, step: 0.05, unit: " s", def: 0.35, onInput: save("park_after_s") });
  setSl.disarm = new Slider($("#setDisarm"), { min: 5, max: 600, step: 5, unit: " s", def: 120, onInput: save("auto_disarm_s") });
  $("#savePorts").onclick = () => {
    const ins = [$("#setPortCm"), $("#setPortWrc")];
    const bad = ins.filter(i => { const x = numberIn(i); return x == null || !Number.isInteger(x) || x < 1024 || x > 65535; });
    if (bad.length) return formError(bad, "UDP ports are whole numbers from 1024 to 65535.");
    if (numberIn(ins[0]) === numberIn(ins[1])) return formError(ins, "DiRT/F1 and WRC need different ports.");
    act("settings", { port_codemasters: numberIn(ins[0]), port_wrc: numberIn(ins[1]), accept_lan_telemetry: $("#setLan").checked })
      .then(() => toast("Telemetry settings saved.", "ok")).catch(() => {});
  };
  $("#setFlight").onchange = e => act("settings", { flight_input: e.target.value }).then(() => toast("Flight input saved.", "ok")).catch(() => {});
  $("#setFlightInv").onchange = e => act("settings", { flight_invert_pitch: e.target.checked }).catch(() => {});
  $("#setMin").onchange = e => act("settings", { start_minimized: e.target.checked });
  $("#setArt").onchange = e => act("settings", { art_online: e.target.checked }).then(() => refreshArt()).catch(() => {});
  $("#setStartup").onchange = e => act("startup", e.target.checked).then(() => toast(e.target.checked ? "Vektor will start with Windows." : "Removed from startup.", "ok")).catch(() => { e.target.checked = !e.target.checked; });
}
function renderSettings() {
  const s = S.settings;
  setSl.ramp.value(s.ramp_s); setSl.speed.value(s.max_speed); setSl.park.value(s.park_after_s); setSl.disarm.value(s.auto_disarm_s);
  if (!settingsFilled) {
    settingsFilled = true;
    $("#setPortCm").value = s.port_codemasters; $("#setPortWrc").value = s.port_wrc; $("#setLan").checked = !!s.accept_lan_telemetry;
    $("#setMin").checked = !!s.start_minimized;
    $("#setArt").checked = s.art_online !== false;
    $("#setFlight").value = s.flight_input || "auto"; $("#setFlightInv").checked = !!s.flight_invert_pitch;
    act("startup_state", null, true).then(v => $("#setStartup").checked = !!v).catch(() => {});
    $("#aboutKv").innerHTML = `<span class="k">Version</span><span class="v">Vektor ${S.version}${META.stage ? " " + META.stage : ""}</span><span class="k">Status</span><span class="v">Beta. It is still being tested, so expect bugs, and keep the rig\'s own emergency stop in reach whenever it is armed.</span><span class="k">Made by</span><span class="v">Anwar Khan</span><span class="k">Licence</span><span class="v">Free for personal, non-commercial use. Please don\'t sell Vektor or share copies of it; link people to the website instead.</span><span class="k">Credits</span><span class="v">The 6DOF output uses the serial format of the open-source 6DOF rotary Stewart controller by Christopher Knauf (knaufinator), github.com/knaufinator. Thank you, Chris. The SFX4 protocol and firmware come from SFX4 Motion, MIT licence. Full notices are in THIRD_PARTY.md.</span><span class="k">Game art</span><span class="v">Pictures of games come from your own launchers and belong to their publishers. Vektor isn't affiliated with or endorsed by any of them. © Anwar Khan. Vektor was created using assets and imagery from Elite Dangerous, with the permission of Frontier Developments plc, for non-commercial purposes. It is not endorsed by nor reflects the views or opinions of Frontier Developments and no employee of Frontier Developments was involved in the making of it.</span><span class="k">Settings</span><span class="v">%APPDATA%\\Vektor</span>`;
  }
}

/* ------------------------------------------------------------------ boot */
(async function boot() {
  try { META = await api("/api/meta"); } catch (e) { setTimeout(boot, 1000); return; }
  await loadCustomIcons();
  readThemeColors();
  buildTuneHeader(); buildRig(); watchRigEdits(); buildSettings(); buildThemes();
  await loadRigData();
  if (window.Garage) Garage.build();
  if (window.Styles) Styles.build();
  try { S = await api("/api/state"); if (S && S.events) lastEvent = Math.max(0, ...S.events.map(e => e[0])); } catch (_) {}
  if (window.Dash) Dash.build();
  connectStream();
  resizeCanvases();
  setTimeout(() => { started = true; }, 400);
  await loadProfile(tuneGame).catch(() => {});
  requestAnimationFrame(frame);
})();
