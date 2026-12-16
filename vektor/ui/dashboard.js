"use strict";
/* Drive page layout (move, resize, hide and add widgets; pick live values), the session widget, the
   Sessions history on the Recordings page, and the HUD / stream view setup. All display only: the layout
   and HUD options are stored as display preferences and nothing here sends motion. */
(function () {
  const V = window.VkValues;
  const NAMES = { platform: "Platform", axes: "Axes", gforce: "G-forces", scope: "Telemetry", session: "Session", values: "Live values" };
  const DEF = { order: ["platform", "axes", "gforce", "scope", "session", "values"], hidden: [], size: { platform: "big", scope: "wide" }, values: V.DEFAULT };
  const SIZE_NEXT = { normal: "wide", wide: "big", big: "normal" };
  let cfg = null, editing = false, sess = null, sessAt = 0, saveT = 0, valT = 0, loadedFrom = null;

  const clone = x => JSON.parse(JSON.stringify(x));
  function normalize(c) {
    c = Object.assign(clone(DEF), c || {});
    c.order = [...c.order.filter(w => NAMES[w]), ...DEF.order.filter(w => !(c.order || []).includes(w))];
    c.hidden = (c.hidden || []).filter(w => NAMES[w]);
    c.size = Object.assign({}, c.size || {});
    c.values = (c.values || []).filter(v => V.BY[v]);
    return c;
  }
  function save() {
    clearTimeout(saveT);
    saveT = setTimeout(() => post("/api/ui", { dashboard: cfg }).catch(e => toast(e.message, "error")), 300);
  }
  const SIZES = [["normal", "Normal"], ["wide", "Full width"], ["big", "Large"]];
  function apply() {
    const box = $("#dash");
    for (const id of cfg.order) { const p = box.querySelector(`:scope > [data-w="${id}"]`); if (p) box.append(p); }
    for (const p of $$("#dash > [data-w]")) {
      const id = p.dataset.w, size = cfg.size[id] || "normal";
      p.classList.toggle("hidden", cfg.hidden.includes(id));
      p.classList.toggle("hero", size === "big");
      p.classList.toggle("wide", size === "wide");
      p.querySelector(".dash-edit")?.remove();
      if (editing) p.prepend(editBar(id, size));
    }
    box.classList.toggle("editing", editing);
    const tray = $("#dashTray");
    tray.classList.toggle("hidden", !editing);
    tray.innerHTML = "";
    if (editing) {
      tray.append(el("span", { class: "hint" }, "Drag a widget by its handle to move it, pick its size, or hide it."));
      if (cfg.hidden.length) {
        tray.append(el("span", { class: "tray-sep" }), el("span", { class: "hint" }, "Hidden:"));
        for (const id of cfg.hidden) tray.append(el("button", { type: "button", class: "chip", title: `Show ${NAMES[id]} again`,
          onclick: () => { cfg.hidden = cfg.hidden.filter(x => x !== id); changed(); } }, "+ " + NAMES[id]));
      }
    }
    $("#dashEdit").textContent = editing ? "Done" : "Customize";
    $("#dashEdit").classList.toggle("btn", editing); $("#dashEdit").classList.toggle("small", editing);
    $("#dashEdit").classList.toggle("ghost", !editing);
    $("#dashEdit").setAttribute("aria-pressed", String(editing));
    $("#dashReset").classList.toggle("hidden", !editing);
    picker();
    renderValues(true);
    resizeCanvases();
    for (const k in rigViews) rigViews[k].dirty = true;
  }
  // the bar each widget gets while customizing: handle, size and hide, in its own strip above the content
  function editBar(id, size) {
    const handle = el("button", { type: "button", class: "dash-handle", title: "Drag to move. Arrow keys move it too.",
      "aria-label": `Move ${NAMES[id]}. Drag, or use the arrow keys.` }, el("span", { class: "grip", "aria-hidden": "true" }), NAMES[id]);
    handle.addEventListener("pointerdown", e => startDrag(e, id, handle));
    handle.addEventListener("keydown", e => {
      const d = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 }[e.key];
      if (!d) return;
      e.preventDefault(); move(id, d);
      $(`#dash > [data-w="${id}"] .dash-handle`)?.focus();
    });
    const seg = el("div", { class: "seg dash-size", role: "group", "aria-label": `Size of ${NAMES[id]}` },
      ...SIZES.map(([k, label]) => el("button", { type: "button", class: k === size ? "on" : "", "aria-pressed": String(k === size),
        onclick: () => { if (k !== size) { cfg.size[id] = k; changed(); } } }, label)));
    const hide = el("button", { type: "button", class: "ghost tiny", title: `Hide ${NAMES[id]}`,
      onclick: () => { cfg.hidden.push(id); changed(); } }, "Hide");
    return el("div", { class: "dash-edit" }, handle, el("div", { class: "inline" }, seg, hide));
  }
  // drag to reorder: the widget moves in the grid as you drag, and the order is saved when you let go
  let drag = null;
  function startDrag(e, id, handle) {
    if (e.button !== 0) return;
    e.preventDefault();
    const panel = handle.closest("[data-w]");
    drag = { id, panel, x: e.clientX, y: e.clientY, moved: false };
    // listen on the window: moving the widget in the grid re-inserts the handle, which drops pointer capture
    const onMove = ev => {
      if (!drag) return;
      if (!drag.moved && Math.hypot(ev.clientX - drag.x, ev.clientY - drag.y) < 6) return;
      if (!drag.moved) { drag.moved = true; panel.classList.add("dragging"); document.body.classList.add("dash-dragging"); }
      const under = document.elementsFromPoint(ev.clientX, ev.clientY).map(n => n.closest && n.closest("#dash > [data-w]")).find(n => n && n !== panel);
      if (!under) return;
      const r = under.getBoundingClientRect(), wideish = r.width > $("#dash").clientWidth * 0.7;
      const after = wideish ? ev.clientY > r.top + r.height / 2 : ev.clientX > r.left + r.width / 2;
      const ref = after ? under.nextElementSibling : under;
      if (ref !== panel && panel.nextElementSibling !== ref) { $("#dash").insertBefore(panel, ref); resizeCanvases(); }
    };
    const onUp = () => {
      removeEventListener("pointermove", onMove); removeEventListener("pointerup", onUp); removeEventListener("pointercancel", onUp);
      panel.classList.remove("dragging"); document.body.classList.remove("dash-dragging");
      const was = drag && drag.moved; drag = null;
      if (!was) return;
      const order = $$("#dash > [data-w]").map(p => p.dataset.w);
      if (JSON.stringify(order) !== JSON.stringify(cfg.order)) { cfg.order = order; changed(); }
    };
    addEventListener("pointermove", onMove); addEventListener("pointerup", onUp); addEventListener("pointercancel", onUp);
  }
  function move(id, d) {
    // step past hidden widgets, so one press always moves it on screen
    const vis = cfg.order.filter(w => !cfg.hidden.includes(w)), i = vis.indexOf(id), j = i + d;
    if (i < 0 || j < 0 || j >= vis.length) return;
    const a = cfg.order.indexOf(id), b = cfg.order.indexOf(vis[j]);
    [cfg.order[a], cfg.order[b]] = [cfg.order[b], cfg.order[a]];
    changed();
  }
  function changed() { apply(); save(); }

  /* ---------------- live values */
  function picker() {
    const box = $("#valsPick");
    box.classList.toggle("hidden", !editing);
    if (!editing) { box.innerHTML = ""; return; }
    box.innerHTML = "";
    const groups = {};
    for (const v of V.LIST) (groups[v[6]] = groups[v[6]] || []).push(v);
    for (const [g, list] of Object.entries(groups)) {
      box.append(el("div", { class: "vp-group" }, el("small", {}, g), ...list.map(v => el("label", { class: "check" },
        el("input", { type: "checkbox", checked: cfg.values.includes(v[0]), onchange: e => {
          cfg.values = e.target.checked ? [...cfg.values, v[0]] : cfg.values.filter(x => x !== v[0]); save(); renderValues(true);
        } }), v[1]))));
    }
  }
  function renderValues(force) {
    if (!S || (!force && performance.now() - valT < 100)) return;
    valT = performance.now();
    const box = $("#valsBox");
    const P = V.physical(S, V.shownPose(S));
    if (force || box.childElementCount !== cfg.values.length) {
      box.innerHTML = "";
      if (!cfg.values.length) box.append(el("p", { class: "note tight" }, "No values picked. Press Customize to choose some."));
      for (const id of cfg.values) box.append(el("div", { class: "val", "data-v": id }, el("small"), el("b"), el("i")));
    }
    for (const t of box.querySelectorAll(".val")) {
      const r = V.read(t.dataset.v, S, sess, P);
      t.children[0].textContent = r.label; t.children[1].textContent = r.text; t.children[2].textContent = r.unit;
    }
  }

  /* ---------------- session */
  async function pollSession() {
    if (performance.now() - sessAt < 1000) return;
    sessAt = performance.now();
    try { sess = await api("/api/session"); } catch (_) { return; }
    if (page === "drive") renderSession($("#sessBox"), sess.live || sess.last, !!sess.live);
    $("#sessHint").textContent = !sess.ok ? "Statistics are off for this run" : sess.live ? "Live" : sess.last ? "Last session" : "";
  }
  function tiles(rows) {
    return rows.filter(Boolean).map(([k, v, sub]) => `<div class="st"><small>${k}</small><b>${v}</b>${sub ? `<i>${sub}</i>` : ""}</div>`).join("");
  }
  const mmss = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
  function renderSession(box, s, live) {
    if (!box) return;
    if (!s) { box.innerHTML = `<p class="note tight">No session yet. Drive for a few seconds and the peaks show up here, live and afterwards.</p>`; return; }
    const pk = (a, label) => s.peak && s.peak[a] ? [label, `${s.peak[a].value}${s.peak[a].unit === "°" ? "°" : " " + s.peak[a].unit}`, `${Math.round(s.peak[a].share * 100)}% of range`] : null;
    box.innerHTML = `<div class="sess-head">${live ? '<span class="badge ok">Live</span>' : ""}<b>${s.game_name || s.game}</b><span>${s.started} · ${mmss(s.duration_s)} · ${s.rig}</span></div>`
      + `<div class="sess-tiles">${tiles([
        ["Top speed", `${s.top_speed_kmh} km/h`], ["Distance", `${s.distance_km} km`], ["Armed", mmss(s.armed_s)],
        ["Hardest braking", `${s.g.brake} g`], ["Hardest acceleration", `${s.g.accel} g`], ["Hardest cornering", `${s.g.lat} g`], ["Biggest bump", `${s.g.vert} g`],
        pk("pitch", "Max pitch"), pk("roll", "Max roll"), pk("heave", "Max heave"), pk("yaw", "Max yaw"), pk("surge", "Max surge"), pk("sway", "Max sway"),
        ["Near full range", `${s.near_full_pct}%`, "of the time"],
        s.scaled_pct != null ? ["Out of stroke", `${s.scaled_pct}%`, "frames the controller scaled"] : null,
        s.actuators ? ["Actuator travel", `${Math.max(...s.actuators.travel_m).toFixed(1)} m`, `${Math.max(...s.actuators.reversals)} direction changes`] : null,
      ])}</div>`;
  }

  /* ---------------- sessions history (Recordings page) */
  let sessions = [], cur = null;
  async function loadSessions() {
    try { sessions = (await api("/api/sessions")).sessions; } catch (_) { sessions = []; }
    const box = $("#sessList"); box.innerHTML = "";
    if (!sessions.length) box.append(el("p", { class: "note tight" }, "Nothing saved yet. Sessions longer than 20 seconds are kept here."));
    for (const s of sessions) {
      box.append(el("div", { class: "row sess-row" + (cur === s.id ? " on" : ""), "data-id": s.id },
        el("div", {}, el("b", {}, s.game_name || s.game), el("small", {}, `${s.started} · ${mmss(s.duration_s)} · ${s.top_speed_kmh} km/h · ${Math.max(s.g.brake, s.g.lat).toFixed(2)} g`)),
        el("button", { class: "ghost", onclick: () => openSession(s.id) }, "View")));
    }
    if (cur && !sessions.some(s => s.id === cur)) { cur = null; $("#sessDetail").classList.add("hidden"); }
  }
  async function openSession(id) {
    let d;
    try { d = await api("/api/sessions/" + encodeURIComponent(id)); } catch (e) { return toast(e.message, "error"); }
    cur = id;
    $$("#sessList .row").forEach(i => i.classList.toggle("on", i.dataset.id === id));
    $("#sessDetail").classList.remove("hidden");
    $("#sdTitle").textContent = `${d.summary.game_name || d.summary.game} · ${d.summary.started}`;
    renderSession($("#sdBox"), d.summary, false);
    chart(d);
    const b = $("#sdDelete"); delete b.dataset.confirm; b.textContent = "Delete";
  }
  function chart(d) {
    const c = $("#sdChart"), f = fitCanvas(c);
    if (!f) return;
    const { g, w, h } = f, tl = d.timeline, cols = d.columns;
    g.clearRect(0, 0, w, h);
    if (tl.length < 2) return;
    const T = tl[tl.length - 1][0] || 1, ix = k => cols.indexOf(k);
    const series = [["speed", TC.text, x => x / Math.max(1, Math.max(...tl.map(r => r[ix("speed")])))],
      ["surge_g", TC.axes.surge, x => x / 2], ["sway_g", TC.axes.sway, x => x / 2],
      ["pitch", TC.axes.pitch, x => x / Math.max(0.1, Math.max(...tl.map(r => Math.abs(r[ix("pitch")]))))]];
    g.strokeStyle = TC.line2; g.globalAlpha = 0.5; g.beginPath(); g.moveTo(0, h / 2); g.lineTo(w, h / 2); g.stroke(); g.globalAlpha = 1;
    for (const [k, col, scale] of series) {
      const j = ix(k);
      g.strokeStyle = col; g.lineWidth = 1.4; g.beginPath();
      tl.forEach((r, i) => { const x = r[0] / T * w, y = h / 2 - Math.max(-1, Math.min(1, scale(r[j]))) * (h / 2 - 6); i ? g.lineTo(x, y) : g.moveTo(x, y); });
      g.stroke();
    }
    $("#sdLegend").innerHTML = `<span><i style="background:${TC.text}"></i>Speed</span><span><i style="background:${TC.axes.surge}"></i>Longitudinal g</span>`
      + `<span><i style="background:${TC.axes.sway}"></i>Lateral g</span><span><i style="background:${TC.axes.pitch}"></i>Rig pitch</span>`;
  }

  /* ---------------- HUD and stream view */
  // must match vektor/platform/overlay.py SIZES
  const HUD_SIZES = { row: { s: [300, 150], m: [360, 180], l: [440, 220] }, col: { s: [210, 220], m: [250, 270], l: [310, 330] } };
  function hudOpts() {
    return { show: $$("#hudShow input").filter(i => i.checked).map(i => i.dataset.k), layout: $("#hudLayout").value,
      size: $("#hudSize").value, corner: $("#hudCorner").value, opacity: 1 - +$("#hudOpacity").value / 100,   // the slider is how see-through it is clickthrough: $("#hudClick").checked,
      values: cfg.values, scale: +$("#obsSize").value || 1 };
  }
  function hudQuery(o, mode) {
    const q = new URLSearchParams({ mode, show: o.show.join(","), layout: o.layout, scale: String(o.scale) });
    if (o.values.length) q.set("values", o.values.join(","));
    return q.toString();
  }
  function hudRefresh() {
    const o = hudOpts();
    $("#obsUrl").value = `${location.origin}/overlay.html?${hudQuery(o, "stream")}`;
    const src = `overlay.html?${hudQuery(Object.assign({}, o, { scale: 1 }), "hud")}`;
    if ($("#hudFrame").getAttribute("src") !== src) $("#hudFrame").setAttribute("src", src);
    const [w, h] = HUD_SIZES[o.layout][o.size];            // the preview is the panel at its real size
    Object.assign($("#hudFrame").style, { width: w + "px", height: h + "px" });
    $("#hudSizeNote").textContent = `${w} × ${h} at 100% display scaling`;
  }
  // Changes apply to an open HUD straight away (a short pause first, so dragging a slider doesn't flood it)
  let _liveT = null;
  function hudLive() {
    clearTimeout(_liveT);
    _liveT = setTimeout(async () => {
      try {
        const st = await api("/api/hud");
        if (!st.open) return;
        const r = await post("/api/hud", Object.assign({ on: true }, hudOpts()));
        $("#hudMsg").textContent = r.result.open ? "Changes applied to the open HUD." : r.result.message;
      } catch (_) { /* the next change tries again */ }
    }, 350);
  }
  function hudModal() {
    const h = (S && S.ui && S.ui.hud) || {};
    if (h.show) $$("#hudShow input").forEach(i => { i.checked = h.show.includes(i.dataset.k); });
    if (h.layout) $("#hudLayout").value = h.layout;
    if (h.size) $("#hudSize").value = h.size;
    if (h.corner) $("#hudCorner").value = h.corner;
    if (h.opacity) $("#hudOpacity").value = Math.round((1 - h.opacity) * 100);
    if (h.clickthrough != null) $("#hudClick").checked = !!h.clickthrough;
    $("#hudModal").classList.remove("hidden");
    hudRefresh();
  }

  window.Dash = {
    build() {
      cfg = normalize(S && S.ui && S.ui.dashboard);
      loadedFrom = S && S.ui ? JSON.stringify(S.ui.dashboard) : null;
      $("#dashEdit").onclick = () => { editing = !editing; apply(); };
      $("#dashReset").onclick = () => {                     // layout only: the live values you picked stay
        cfg = normalize({ values: cfg.values }); changed(); toast("Layout reset to the default.", "ok");
      };
      $("#hudBtn").onclick = hudModal;
      $("#hudClose").onclick = () => { $("#hudModal").classList.add("hidden"); $("#hudFrame").removeAttribute("src"); };
      // (its own name: this used to be called "changed" too, which hid the layout one and broke Reset layout)
      const hudChanged = () => { hudRefresh(); hudLive(); };
      for (const id of ["hudLayout", "hudSize", "hudCorner", "obsSize", "hudClick"]) $("#" + id).onchange = hudChanged;
      $("#hudOpacity").oninput = hudChanged;
      $$("#hudShow input").forEach(i => { i.onchange = hudChanged; });
      $("#obsCopy").onclick = async () => {
        try { await navigator.clipboard.writeText($("#obsUrl").value); toast("Copied. Paste it into an OBS Browser source.", "ok"); }
        catch (_) { $("#obsUrl").select(); toast("Press Ctrl+C to copy the address.", "info"); }
      };
      $("#hudOpen").onclick = async () => {
        try {
          const r = await post("/api/hud", Object.assign({ on: true }, hudOpts()));
          $("#hudMsg").textContent = r.result.message;
          toast(r.result.message, r.result.open ? "ok" : "warn", 6000);
        } catch (e) { toast(e.message, "error"); }
      };
      $("#hudOff").onclick = async () => {
        try { const r = await post("/api/hud", { on: false }); toast(r.result.closed ? "HUD closed." : "No HUD window was open.", "info"); }
        catch (e) { toast(e.message, "error"); }
      };
      $("#sdDelete").onclick = async () => {
        const b = $("#sdDelete");
        if (b.dataset.confirm !== cur) {
          b.dataset.confirm = cur; b.textContent = "Delete this session?";
          clearTimeout(b._t); b._t = setTimeout(() => { delete b.dataset.confirm; b.textContent = "Delete"; }, 3000); return;
        }
        try { await post("/api/session/delete", { id: cur }); cur = null; $("#sessDetail").classList.add("hidden"); loadSessions(); }
        catch (e) { toast(e.message, "error"); }
      };
      apply();
    },
    tick() {
      if (!cfg) return;
      if (!editing && S && S.ui && JSON.stringify(S.ui.dashboard) !== loadedFrom) {      // changed in another window
        loadedFrom = JSON.stringify(S.ui.dashboard);
        if (JSON.stringify(normalize(S.ui.dashboard)) !== JSON.stringify(cfg)) { cfg = normalize(S.ui.dashboard); apply(); }
      }
      pollSession();
      renderValues(false);
    },
    loadSessions,
    values: () => (cfg ? cfg.values : V.DEFAULT),
  };
})();
