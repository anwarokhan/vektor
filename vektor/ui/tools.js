/* Vektor tools: the motion flight recorder, ghost lap (compare two styles on a recording) and the rig setup
   wizard. Uses app.js's helpers ($, $$, el, api, post, act, toast, fitCanvas, TC, AXES, AXIS_LABEL, S, META). */
(function () {
  "use strict";
  const STATE_COL = { off: "#6b7280", arming: "#f5a524", live: "#22c55e", parked: "#38bdf8", ending: "#a78bfa" };
  const fmtT = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

  /* ================================================================ flight recorder */
  let flCur = null, flData = null;
  async function loadFlight() {
    let d;
    try { d = await api("/api/flight"); } catch (_) { return; }
    const box = $("#flList"); box.innerHTML = "";
    if (!d.saves.length) {
      box.append(el("div", { class: "empty" }, "Nothing saved yet. Vektor keeps the last minute and saves it when you press STOP, when the rig connection drops, or when you press Save the last minute."));
      $("#flDetail").classList.add("hidden");
      return;
    }
    for (const r of d.saves) {
      box.append(el("button", { class: "row" + (r.name === flCur ? " on" : ""), "data-n": r.name, onclick: () => openFlight(r.name) },
        el("span", { class: "name" }, r.reason), el("span", { class: "meta" }, `${r.saved} · ${Math.round(r.seconds)} s · ${r.events} event${r.events === 1 ? "" : "s"}`)));
    }
  }
  async function openFlight(name) {
    try { flData = await api("/api/flight/" + encodeURIComponent(name)); } catch (e) { return toast(e.message, "error"); }
    flCur = name;
    $$("#flList .row").forEach(r => r.classList.toggle("on", r.dataset.n === name));
    $("#flDetail").classList.remove("hidden");
    $("#flTitle").textContent = `${flData.reason} · ${flData.saved}`;
    $("#flExport").href = "/api/flight/" + encodeURIComponent(name) + "?download=1";
    $("#flExport").setAttribute("download", name);
    const del = $("#flDelete"); delete del.dataset.confirm; del.textContent = "Delete";
    const ev = $("#flEvents"); ev.innerHTML = "";
    flData.events.forEach((e, i) => ev.append(el("li", { class: e[1] }, el("b", {}, `${i + 1}`), ` ${e[0].toFixed(1)} s  `, e[2])));
    if (!flData.events.length) ev.append(el("li", {}, "No messages in this minute."));
    drawFlight();
  }
  function drawFlight() {
    const c = $("#flChart"), f = fitCanvas(c);
    if (!f || !flData) return;
    const { g, w, h } = f, d = flData, n = d.t.length;
    g.clearRect(0, 0, w, h);
    if (n < 2) return;
    const T = d.t[n - 1] || 1, band = 14, top = 6, ph = h - band - 10 - top, mid = top + ph / 2;
    const X = t => 4 + t / T * (w - 8), Y = v => mid - Math.max(-1.1, Math.min(1.1, v)) * (ph / 2 - 2);
    g.strokeStyle = TC.line2; g.globalAlpha = 0.6; g.beginPath(); g.moveTo(0, mid); g.lineTo(w, mid); g.stroke(); g.globalAlpha = 1;
    const used = d.axes.filter(a => d.out[a].some(v => Math.abs(v) > 1e-4) || d.target[a].some(v => Math.abs(v) > 1e-4));
    for (const a of used) {
      g.strokeStyle = TC.axes[a] || TC.text;
      g.setLineDash([3, 3]); g.globalAlpha = 0.45; g.lineWidth = 1; g.beginPath();
      d.target[a].forEach((v, i) => i ? g.lineTo(X(d.t[i]), Y(v)) : g.moveTo(X(d.t[i]), Y(v))); g.stroke();
      g.setLineDash([]); g.globalAlpha = 1; g.lineWidth = 1.6; g.beginPath();
      d.out[a].forEach((v, i) => i ? g.lineTo(X(d.t[i]), Y(v)) : g.moveTo(X(d.t[i]), Y(v))); g.stroke();
    }
    // safety state band, and a thin line where game data was fresh
    const by = h - band - 4;
    for (let i = 0; i < n - 1; i++) {
      g.fillStyle = STATE_COL[d.states[d.state[i]]] || "#666";
      g.fillRect(X(d.t[i]), by, Math.max(1, X(d.t[i + 1]) - X(d.t[i]) + 0.5), band - 5);
      if (d.fresh[i]) { g.fillStyle = TC.acc; g.fillRect(X(d.t[i]), by + band - 3, Math.max(1, X(d.t[i + 1]) - X(d.t[i]) + 0.5), 2); }
    }
    // events
    g.font = `600 10px ${TC.mono || "monospace"}`; g.textBaseline = "top";
    d.events.forEach((e, i) => {
      const x = X(e[0]);
      g.strokeStyle = e[1] === "error" ? "#ef4444" : e[1] === "warn" ? "#f5a524" : TC.mut; g.globalAlpha = 0.8;
      g.beginPath(); g.moveTo(x, top); g.lineTo(x, by - 2); g.stroke(); g.globalAlpha = 1;
      g.fillStyle = g.strokeStyle; g.fillText(String(i + 1), x + 2, top);
    });
    $("#flLegend").innerHTML = used.map(a => `<span><i style="background:${TC.axes[a]}"></i>${AXIS_LABEL[a]}</span>`).join("")
      + `<span class="dim">solid: sent · dashed: asked for</span>`
      + Object.entries(STATE_COL).map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("")
      + `<span><i style="background:${TC.acc}"></i>game data fresh</span>`;
  }
  function wireFlight() {
    $("#flSave").onclick = async () => {
      try { const r = await act("flight_save"); toast("Saved the last minute.", "ok"); flCur = r.name; setTimeout(async () => { await loadFlight(); openFlight(r.name); }, 400); }
      catch (_) {}
    };
    $("#flDelete").onclick = async () => {
      const b = $("#flDelete");
      if (!b.dataset.confirm) { b.dataset.confirm = "1"; b.textContent = "Delete? Click again"; return; }
      try { await act("flight_delete", flCur); flCur = null; $("#flDetail").classList.add("hidden"); loadFlight(); } catch (_) {}
    };
    addEventListener("resize", () => { if (flData && !$("#flDetail").classList.contains("hidden")) drawFlight(); });
  }

  /* ================================================================ ghost lap */
  let ghRec = null, ghData = null, ghAxis = null;
  async function openGhost(rec) {
    ghRec = rec;
    const p = $("#ghostPanel"); p.classList.remove("hidden");
    $("#ghTitle").textContent = `Compare two styles on ${rec.name}`;
    $("#ghResult").classList.add("hidden");
    const game = rec.game && META.games[rec.game] ? rec.game : "ac";
    $("#ghGame").textContent = META.games[game] ? META.games[game].name : game;
    const opts = [["current", "Your profile"]];
    try {
      const st = await api(`/api/styles?game=${encodeURIComponent(game)}`);
      for (const s of st.styles) opts.push(["style:" + s.id, s.name]);
    } catch (_) { /* your profile only */ }
    for (const [sel, def] of [["#ghA", "current"], ["#ghB", opts[1] ? opts[1][0] : "current"]]) {
      const s = $(sel); s.innerHTML = "";
      for (const [v, t] of opts) s.append(el("option", { value: v }, t));
      s.value = def;
    }
    p.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  async function runGhost() {
    const b = $("#ghRun"); b.disabled = true; b.textContent = "Comparing…";
    try {
      const r = await post("/api/ghost", { name: ghRec.name, a: $("#ghA").value, b: $("#ghB").value });
      ghData = r.result;
      ghAxis = ghData.axes.includes(ghAxis) ? ghAxis : (ghData.axes.includes("pitch") ? "pitch" : ghData.axes[0]);
      $("#ghResult").classList.remove("hidden");
      renderGhost();
    } catch (e) { toast(e.message, "error"); }
    finally { b.disabled = false; b.textContent = "Compare"; }
  }
  function renderGhost() {
    const d = ghData, seg = $("#ghAxes"); seg.innerHTML = "";
    for (const a of d.axes) seg.append(el("button", { class: a === ghAxis ? "on" : "", onclick: () => { ghAxis = a; renderGhost(); } }, AXIS_LABEL[a]));
    drawGhost();
    const rows = [["Biggest movement", s => pct(s.peak)], ["Average movement", s => pct(s.average)],
      ["Time against the limit", s => `${(s.clipped * 100).toFixed(1)}%`], ["Fastest change", s => `${pct(s.fastest)}/s`],
      ["Follows the g-force after", s => s.lag_ms == null ? "—" : `${s.lag_ms} ms`]];
    const tb = $("#ghStats"); tb.innerHTML = "";
    tb.append(el("tr", {}, el("th", {}, AXIS_LABEL[ghAxis]), ...d.runs.map((r, i) => el("th", { class: "gh" + i }, r.name))));
    for (const [label, f] of rows) {
      const vals = d.runs.map(r => r.stats[ghAxis] ? f(r.stats[ghAxis]) : "—");
      if (label.startsWith("Follows") && !["pitch", "roll"].includes(ghAxis)) continue;
      tb.append(el("tr", {}, el("td", {}, label), ...vals.map(v => el("td", {}, v))));
    }
    $("#ghNote").textContent = verdict(d, ghAxis);
  }
  const pct = v => `${Math.round(v * 100)}%`;
  function verdict(d, a) {
    const [A, B] = d.runs.map(r => r.stats[a]);
    if (!A || !B) return "";
    const bits = [];
    if (Math.abs(A.clipped - B.clipped) > 0.005) bits.push(`${(A.clipped > B.clipped ? d.runs[0] : d.runs[1]).name} spends more time against its limit (it has more to give than the rig's range allows).`);
    if (Math.abs(A.peak - B.peak) > 0.05) bits.push(`${(A.peak > B.peak ? d.runs[0] : d.runs[1]).name} moves further.`);
    if (A.lag_ms != null && B.lag_ms != null && Math.abs(A.lag_ms - B.lag_ms) >= 40) bits.push(`${(A.lag_ms < B.lag_ms ? d.runs[0] : d.runs[1]).name} reacts ${Math.abs(A.lag_ms - B.lag_ms)} ms sooner.`);
    return (bits.join(" ") || "These two move this axis about the same.") + " Both shown at 100% intensity; nothing is sent to the rig.";
  }
  function drawGhost() {
    const c = $("#ghChart"), f = fitCanvas(c);
    if (!f || !ghData) return;
    const { g, w, h } = f, d = ghData, t = d.t, n = t.length, T = t[n - 1] || 1, mid = h / 2;
    g.clearRect(0, 0, w, h);
    const X = x => 4 + x / T * (w - 8), Y = v => mid - Math.max(-1.1, Math.min(1.1, v)) * (h / 2 - 8);
    g.strokeStyle = TC.line2; g.globalAlpha = 0.6; g.beginPath(); g.moveTo(0, mid); g.lineTo(w, mid); g.stroke(); g.globalAlpha = 1;
    const cols = [TC.axes.surge, TC.axes.pitch];          // blue and amber: two runs that never look alike
    d.runs.forEach((r, k) => {
      const v = r.out[ghAxis]; if (!v) return;
      g.strokeStyle = cols[k]; g.lineWidth = k ? 1.3 : 1.8; g.globalAlpha = k ? 0.95 : 0.8; g.beginPath();
      v.forEach((y, i) => i ? g.lineTo(X(t[i]), Y(y)) : g.moveTo(X(t[i]), Y(y))); g.stroke();
    });
    g.globalAlpha = 1;
    g.fillStyle = TC.mut; g.font = `10px ${TC.mono || "monospace"}`; g.textBaseline = "bottom";
    for (let s = 0; s <= T; s += T > 120 ? 30 : 10) g.fillText(fmtT(s), X(s) + 2, h - 1);
    $("#ghLegend").innerHTML = d.runs.map((r, k) => `<span><i style="background:${cols[k]}"></i>${r.name}</span>`).join("");
    $$("#ghStats th.gh0").forEach(e => e.style.color = cols[0]); $$("#ghStats th.gh1").forEach(e => e.style.color = cols[1]);
  }
  function wireGhost() {
    $("#ghRun").onclick = runGhost;
    $("#ghClose").onclick = () => $("#ghostPanel").classList.add("hidden");
    addEventListener("resize", () => { if (ghData && !$("#ghostPanel").classList.contains("hidden")) drawGhost(); });
  }

  /* ================================================================ setup wizard */
  const DIRS = {
    heave: ["Heave", "The whole seat rises straight up."],
    pitch: ["Pitch", "The front rises (your feet go up, your back goes down)."],
    roll: ["Roll", "The right side rises (you tip toward your left)."],
    surge: ["Surge", "The seat slides forward, toward the wheel."],
    sway: ["Sway", "The seat slides to your right."],
    yaw: ["Yaw", "The seat turns to your right (clockwise from above)."],
  };
  let wz = null;
  function wzOpen() {
    wz = { step: 0, results: {}, backup: null, view: null };
    $("#wizModal").classList.remove("hidden");
    wzRender();
  }
  async function wzClose() {
    if (S && S.test) { try { await act("test_signal", { on: false }, true); } catch (_) {} }
    $("#wizModal").classList.add("hidden");
    wz = null;
  }
  function wzCheck(ok, text, warn) { return el("li", { class: ok ? "ok" : (warn ? "warn" : "bad") }, el("i", { "aria-hidden": "true" }, ok ? "✓" : warn ? "!" : "✕"), text); }
  async function wzRender() {
    if (!wz) return;
    const body = $("#wizBody"); body.innerHTML = "";
    $$("#wizSteps li").forEach((li, i) => { li.classList.toggle("on", i === wz.step); li.classList.toggle("done", i < wz.step); });
    $("#wizBack").disabled = wz.step === 0;
    $("#wizNext").textContent = wz.step === 3 ? "Finish" : "Next";
    const r = S.rig, sfx = r.kind === "sfx4";
    $("#wizView").classList.toggle("hidden", wz.step !== 2);
    if (wz.step === 2 && typeof rigViews !== "undefined" && rigViews.wizCanvas) rigViews.wizCanvas.dirty = true;
    if (wz.step === 0) {
      body.append(el("h4", {}, `Your rig: ${r.title}`));
      const list = el("ul", { class: "wz-checks" });
      if (sfx) {
        const sp = S.sfx4_spacing || {}, c = r.config || {};
        list.append(wzCheck(!sp.warning, sp.warning || `Actuators ${Math.round(sp.length)} × ${Math.round(sp.width)} mm apart, which makes sense for an SFX-100 style frame.`, true));
        list.append(wzCheck(!!c.calibrated, c.calibrated ? "Calibration is marked as measured on your rig." : "The calibration is still the default. Measure your actuators' travel and set it on the Rig page.", true));
        list.append(wzCheck(true, `Range at full scale: heave ±${c.heave} mm, pitch ±${c.pitch}°, roll ±${c.roll}°.`));
      } else {
        list.append(wzCheck(true, `Lanes in order: ${r.order.join(", ")}.`));
        const over = AXES.filter(a => r.use[a] > r.firmware_range[a]);
        list.append(wzCheck(!over.length, over.length ? `Using more than the firmware's range on ${over.join(", ")}.` : "Every axis uses no more than the firmware's range."));
        const inv = AXES.filter(a => r.invert[a]);
        list.append(wzCheck(true, inv.length ? `Inverted: ${inv.join(", ")}.` : "No axes inverted yet."));
      }
      try {
        const st = await api("/api/styles?game=" + encodeURIComponent(S.profile_game && META.games[S.profile_game] ? S.profile_game : "ac"));
        list.append(wzCheck(true, st.rig.text));
      } catch (_) { /* fine */ }
      body.append(list, el("p", { class: "note" }, "Nothing moves on this page. Fix anything marked ! on the Rig page, then come back."));
    } else if (wz.step === 1) {
      body.append(el("h4", {}, "Controller"));
      const list = el("ul", { class: "wz-checks" });
      list.append(wzCheck(r.connected, r.connected ? `Connected on ${r.port}${sfx && r.firmware ? ` (${r.firmware})` : ""}.` : "Not connected. Plug in the controller and press Connect on the Rig page (or pick the simulator)."));
      if (sfx) {
        list.append(wzCheck(r.connected && r.configured, r.configured ? "The controller confirmed this rig's calibration." : "Waiting for the controller to confirm the calibration (it's sent when you connect).", true));
        list.append(wzCheck(r.connected && r.referenced, r.referenced ? "Actuators are referenced (homed)." : "Reference the actuators on the Rig page before checking directions.", true));
      }
      list.append(wzCheck(S.safety.state !== "off", S.safety.state !== "off" ? "Armed." : "Not armed. You can still check directions on screen; arm to check them on the rig.", true));
      body.append(list, el("p", { class: "note" }, "This page updates by itself. Directions can be checked on screen without any of this."));
    } else if (wz.step === 2) {
      const live = S.safety.state === "live";
      body.append(el("h4", {}, "Directions"),
        el("p", { class: "note tight" }, live
          ? "Press Show me: the rig moves slowly one way at a quarter of its range, holds, and comes back. Watch the real rig, compare it with the view above, and say whether it matched."
          : "Press Show me and the view above sweeps that axis on screen (nothing is sent). To check the real rig, arm it: Show me then moves the rig slowly and a little, and you compare."));
      const tbl = el("div", { class: "wz-dirs" });
      for (const a of r.axes) {
        const res = wz.results[a];
        tbl.append(el("div", { class: "wz-dir" + (res === true ? " ok" : res === false ? " bad" : "") },
          el("b", {}, DIRS[a][0]), el("span", {}, DIRS[a][1]),
          el("button", { class: "ghost", onclick: () => wzShow(a) }, wzShowing(a) ? "Stop" : "Show me"),
          el("button", { class: "ghost", onclick: () => { wz.results[a] = true; wzRender(); } }, "It matched"),
          el("button", { class: "ghost", onclick: () => wzWrong(a) }, "It went the other way")));
      }
      body.append(tbl, el("p", { class: "note", id: "wzDirNote" }, wz.note || ""));
    } else {
      body.append(el("h4", {}, "All done"));
      const list = el("ul", { class: "wz-checks" });
      for (const a of r.axes) {
        const v = wz.results[a];
        list.append(wzCheck(v === true, `${DIRS[a][0]}: ${v === true ? "checked" : v === false ? "went the other way" : "not checked"}`, v == null));
      }
      if (wz.backup) list.append(wzCheck(true, `Your setup before the wizard is saved as the rig profile "${wz.backup}".`));
      body.append(list, el("p", { class: "note" }, `Finish saves this setup to your rig profile "${S.rig_profile || "Default"}".`));
    }
  }
  // Armed: the real rig does a slow, small move (test signal). Not armed: a screen-only sweep at most of the
  // range, so the direction is easy to see; nothing is sent.
  const wzShowing = a => (S.test && S.test.axis === a) || (demo.on && demo.axis === a);
  async function wzShow(axis) {
    const armed = S.safety.state === "live";
    try {
      if (wzShowing(axis)) { if (demo.on) demo.on = false; else await act("test_signal", { on: false }, true); }
      else if (armed) { demo.on = false; await act("test_signal", { on: true, axis, amplitude: 0.25, period: 6, shape: "hold" }, true); }
      else { if (S.test) await act("test_signal", { on: false }, true); demo.start(axis, 0.8, 4); }
    } catch (_) {}
    if (typeof syncDemoBtn === "function") syncDemoBtn();
    setTimeout(wzRender, 300);
  }
  async function backupOnce() {
    if (wz.backup) return;
    const name = (S.rig_profile || "Default"), stamp = new Date().toISOString().slice(0, 16).replace("T", " ").replace(":", "-");
    const bname = `${name} before setup ${stamp}`.slice(0, 40);
    await act("rig_profile_save", { name: bname });
    await act("rig_profile_save", { name, overwrite: true });
    wz.backup = bname;
  }
  async function wzWrong(axis) {
    wz.results[axis] = false;
    const note = () => $("#wzDirNote");
    if (S.rig.kind === "knauf6") {
      try {
        await backupOnce();
        const inv = Object.assign({}, S.rig.invert, { [axis]: !S.rig.invert[axis] });
        await act("knauf6", { order: S.rig.order, use: S.rig.use, invert: inv, rate_hz: S.rig.rate_hz });
        wz.results[axis] = null;
        if (typeof resetRigForms === "function") resetRigForms();
        toast(`${DIRS[axis][0]} is now inverted. Vektor stopped the rig to apply it; arm again and press Show me to check.`, "warn", 7000);
      } catch (_) { /* act showed why */ }
    } else {
      const why = { heave: "All four actuators moving the wrong way usually means the motor direction is set the other way round in the servo drives or the firmware.",
        pitch: "The front and back actuators are probably swapped: check that FL/FR are the ones at the front on the controller's outputs.",
        roll: "The left and right actuators are probably swapped: check that FL/RL are the ones on your left." }[axis];
      wz.note = why; wzRender();
      return;
    }
    wzRender();
  }
  function wireWizard() {
    $("#wizOpen").onclick = wzOpen;
    $("#wizClose").onclick = wzClose;
    $("#wizBack").onclick = () => { if (wz && wz.step > 0) { wz.step--; wzRender(); } };
    $("#wizNext").onclick = async () => {
      if (!wz) return;
      if (S.test) { try { await act("test_signal", { on: false }, true); } catch (_) {} }
      if (wz.step < 3) { wz.step++; wzRender(); return; }
      try { await act("rig_profile_save", { name: S.rig_profile || "Default", overwrite: true }); toast("Rig setup saved.", "ok"); } catch (_) {}
      wzClose();
    };
    // keep the controller step current while it's open
    setInterval(() => { if (wz && (wz.step === 1 || wz.step === 2) && !$("#wizModal").classList.contains("hidden")) wzRender(); }, 1500);
  }

  function boot() {
    if (!$("#flPanel")) return;
    wireFlight(); wireGhost(); wireWizard();
    window.VTools = { loadFlight, openGhost };
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot); else boot();
})();
