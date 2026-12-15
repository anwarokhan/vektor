"use strict";
/* HUD window and OBS stream view: the rig moving as Vektor drives it, live g-forces and chosen values.
   Read only: it listens to the same stream as the main window and never posts anything.
   Address options: mode=hud|stream, show=rig,g,values, layout=col|row, scale=0.5..3, values=id,id,... */
(function () {
  const V = window.VkValues;
  const q = new URLSearchParams(location.search);
  const mode = q.get("mode") === "stream" ? "stream" : "hud";
  const show = (q.get("show") || "rig,g,values").split(",");
  const layout = q.get("layout") === "row" ? "row" : "col";
  const scale = Math.max(0.5, Math.min(3, +q.get("scale") || 1));
  const vals = (q.get("values") || "").split(",").filter(v => V.BY[v]);
  // the in-game panel keeps to four values so they stay readable at its small size; the stream view shows all
  const ids = (vals.length ? vals : V.DEFAULT).slice(0, mode === "hud" ? 4 : 40);
  const $ = s => document.querySelector(s);
  // shorter labels for the small in-game panel
  const SHORT = { "Longitudinal g": "Long. g", "Lateral g": "Lat. g", "Hardest braking": "Max braking", "Hardest cornering": "Max cornering" };
  let S = null, sess = null, hexCad = null, view = null, at = 0, sessAt = 0, valAt = 0;

  document.body.classList.add("ov-" + mode, "ov-" + layout);
  if (!show.includes("rig")) document.body.classList.add("ov-norig");
  if (!show.includes("values")) document.body.classList.add("ov-novals");
  // HUD: scale everything to the window, measured against the medium panel, so any size fits without cutting off
  const BASE = layout === "row" ? [360, 180] : [250, 270];
  function fit() {
    const k = mode === "hud" ? Math.max(0.6, Math.min(2.5, Math.min(innerWidth / BASE[0], innerHeight / BASE[1]))) : scale;
    document.documentElement.style.setProperty("--ov-scale", k.toFixed(3));
  }
  fit();
  addEventListener("resize", fit);
  let moveAt = 0, goneSince = 0;
  async function pollMove() {                       // read only: Move HUD on? and the app's theme, to follow it
    if (performance.now() - moveAt < 1000) return;
    moveAt = performance.now();
    try {
      const r = await (await fetch("/api/hud", { cache: "no-store" })).json();
      if (mode === "hud") document.body.classList.toggle("ov-moving", !!r.moving);
      if (r.theme && r.theme !== document.documentElement.dataset.theme) {
        document.documentElement.dataset.theme = r.theme;      // same theme as Vektor's main window
        if (view) view.themeChanged();
      }
      goneSince = 0;
    } catch (_) {
      if (mode !== "hud") return;
      // Vektor has quit or crashed: close the in-game panel instead of leaving a dead window over the game
      goneSince = goneSince || performance.now();
      if (performance.now() - goneSince > 6000) window.close();
    }
  }

  function rigCfg() {
    if (S.rig.kind === "sfx4") return { kind: "sfx4", layout: S.sfx4_layout, config: S.rig.config, spacing: S.sfx4_spacing };
    return { kind: "knauf6", layout: S.hex_layout, cad: hexCad, knauf: { order: S.rig.order, use: S.rig.use, invert: S.rig.invert } };
  }
  function tag() {
    if (!S || performance.now() - at > 2500) return ["NO CONNECTION", "warn"];
    const st = S.safety.state;
    if (st === "live") return [`LIVE · ${(S.game_name || "").toUpperCase()}`, "live"];
    if (st !== "off") return [{ arming: "ARMING", parked: "PARKED", ending: "PARKING" }[st] || st.toUpperCase(), "warn"];
    if (S.fresh) return [`PREVIEW · ${(S.game_name || S.game || "").toUpperCase()}`, ""];
    return ["IDLE · NEUTRAL", ""];
  }
  function build() {
    const box = $("#ovVals");
    box.innerHTML = "";
    for (const id of ids) {
      const d = document.createElement("div");
      d.className = "ov-v"; d.dataset.v = id;
      d.innerHTML = "<small></small><b></b>";
      box.append(d);
    }
  }
  async function pollSession() {
    if (!ids.some(i => i.startsWith("s_")) || performance.now() - sessAt < 1000) return;
    sessAt = performance.now();
    try { sess = await (await fetch("/api/session", { cache: "no-store" })).json(); } catch (_) { /* keep the last */ }
  }
  function frame() {
    if (S) {
      if (view && hexCad) {
        view.setRig(rigCfg());
        const g = show.includes("g") && S.fresh && S.sample && S.game !== "test" ? { lon: S.sample.surge_g, lat: S.sample.sway_g } : null;
        view.setFrame({ key: "ov", t: S.t, pose: V.shownPose(S), mode: S.safety.state === "off" ? "preview" : "out", g });
        view.draw();
      }
      const [t, tone] = tag();
      const el = $("#ovTag");
      if (el.textContent !== t) el.textContent = t;
      el.className = "ov-tag " + tone;
      if (performance.now() - valAt > 100) {
        valAt = performance.now();
        const P = V.physical(S, V.shownPose(S));
        for (const d of document.querySelectorAll(".ov-v")) {
          const r = V.read(d.dataset.v, S, sess, P);
          d.children[0].textContent = mode === "hud" ? (SHORT[r.label] || r.label) : r.label;
          d.children[1].innerHTML = "";
          d.children[1].append(r.text);
          if (r.unit && r.text !== "—") { const u = document.createElement("i"); u.textContent = r.unit; d.children[1].append(u); }
        }
      }
      pollSession();
      pollMove();
    }
    requestAnimationFrame(frame);
  }
  async function boot() {
    try {
      S = await (await fetch("/api/state", { cache: "no-store" })).json();
      hexCad = await (await fetch("assets/hex_cad.json")).json();
    } catch (_) { setTimeout(boot, 1000); return; }
    at = performance.now();
    view = new RigView($("#ovRig"), { id: "overlay-" + mode, interactive: false, chrome: false, tiny: true, zoom: 1.1 });
    view.showG = show.includes("g");
    build();
    const es = new EventSource("/api/stream");
    es.onmessage = e => { try { S = JSON.parse(e.data); at = performance.now(); } catch (_) { /* skip */ } };
    requestAnimationFrame(frame);
  }
  boot();
})();
