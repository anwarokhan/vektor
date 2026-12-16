"use strict";
/* Garage: every saved rig, a showroom to watch any of them move, and CAD import with a review step.
   Watching a rig here is display only: it follows the cue the engine is producing (live game, test or
   replay) and never sends anything. Switching rigs uses the existing rig-profile load, offered only while
   disarmed; a switch to the other rig type first disconnects, so a port never gets the other protocol. */
(function () {
  const SFX_DEFAULTS = { length: 1000, width: 600, travel: 100, margin: 5, center: 50, pulses_per_mm: 100, max_velocity: 100,
    max_acceleration: 50, heave: 20, roll: 4, pitch: 4, invert: 0, calibrated: false };
  const KNAUF_DEFAULTS = { order: ["surge", "sway", "heave", "pitch", "roll", "yaw"],
    use: { surge: 6, sway: 6, heave: 5, pitch: 12, roll: 12, yaw: 10 }, invert: {} };
  let G = null, sel = null, show = null, cards = {}, pending = null, previewView = null, offered = false;

  const kindName = d => (d.rig === "sfx4" ? "SFX4 4DOF" : (d.hex_layout && d.hex_layout.params && d.hex_layout.params.type === "linear") ? "6DOF linear" : "6DOF rotary");
  function cfgFor(d) {
    if (d.rig === "sfx4") {
      const lay = d.sfx4_layout, c = Object.assign({}, SFX_DEFAULTS, d.sfx4_config || {});
      const sp = spacingOf(lay);
      return { kind: "sfx4", layout: lay, config: Object.assign(c, { length: sp.length || c.length, width: sp.width || c.width }), spacing: sp };
    }
    const k = d.knauf6 && d.knauf6.order ? Object.assign({}, KNAUF_DEFAULTS, d.knauf6) : KNAUF_DEFAULTS;
    return { kind: "knauf6", layout: d.hex_layout, cad: RIGDATA.hexCad, knauf: { order: k.order, use: Object.assign({}, KNAUF_DEFAULTS.use, k.use || {}), invert: k.invert || {} } };
  }
  function summary(r) {
    const d = r.data, m = r.meta || {};
    if (m.summary) {
      const s = m.summary;
      return d.rig === "sfx4" ? `${s.front_to_rear_mm} × ${s.left_to_right_mm} mm · ${m.stroke || s.stroke_mm} mm stroke`
        : `rods ${s.rod_length_mm} mm${s.arm_length_mm ? ` · arms ${s.arm_length_mm} mm` : ""} · top ${s.top_radius_mm} mm`;
    }
    if (d.rig === "sfx4") { const sp = spacingOf(d.sfx4_layout); return `${Math.round(sp.length)} × ${Math.round(sp.width)} mm · ${(d.sfx4_config || {}).travel || 100} mm stroke`; }
    const h = d.hex_layout || {};
    return h.preset === "cad" ? "Standard rotary (7.25 in arms)" : h.preset === "custom" ? (META.hex_templates[h.template] || {}).name || "Custom layout" : "Imported";
  }

  async function load() {
    if (!RIGDATA) await loadRigData();
    try { G = await api("/api/garage"); } catch (e) { toast(e.message, "error"); return; }
    render();
  }
  async function useRig(name) {
    const r = G && G.rigs.find(x => x.name === name);
    if (!r || !S) return;
    if (S.safety.state !== "off") return toast("Disarm the rig before switching to another one.", "warn");
    const other = r.data.rig !== S.rig.kind;
    try {
      if (other && (S.rig.connected || S.settings.auto_connect)) {
        const port = S.rig.port;
        await act("disconnect");          // that port speaks the other protocol: close it and stop connecting to it on start
        if (port) toast(`Disconnected ${port === "SIM" ? "the simulator" : port}: it was set up for the other rig type. Connect on the Rig page.`, "info", 7000);
      }
      await act("rig_profile_load", name);
      if (typeof resetRigForms === "function") resetRigForms();
      api("/api/rigprofiles").then(fillProfiles).catch(() => {});
      await load();
      toast(r.data.rig === "sfx4" ? `${name} is in use. Send its calibration on the Rig page before arming.` : `${name} is in use.`,
        r.data.rig === "sfx4" ? "warn" : "ok", 8000);
    } catch (_) { /* act already said why */ }
  }
  /* Your default rig: offered once when Vektor opens on another one. Never switched without your click. */
  function offerDefault() {
    const bar = $("#defaultRigBar");
    if (!bar || !S || offered) return;
    const d = S.default_rig;
    if (!d) return;
    offered = true;
    if (d === S.rig_profile || S.safety.state !== "off") return;
    $("#defaultRigText").textContent = `Your default rig is ${d}, but Vektor is set up for ${S.rig_profile}.`;
    bar.classList.remove("hidden");
    $("#defaultRigUse").onclick = async () => { bar.classList.add("hidden"); if (!G) G = await api("/api/garage"); useRig(d); };
    $("#defaultRigNo").onclick = () => bar.classList.add("hidden");
  }
  function render() {
    const box = $("#garageCards");
    const names = G.rigs.map(r => r.name);
    if (!sel || !names.includes(sel)) sel = G.current;
    box.innerHTML = ""; cards = {};
    for (const r of G.rigs) {
      const c = el("canvas", { class: "gc-canvas", "aria-label": `Drawing of ${r.name}` });
      const inUse = r.name === G.current, isDef = r.name === G.default;
      const card = el("div", { class: "panel gcard" + (r.name === sel ? " on" : ""), "data-n": r.name, tabindex: 0, role: "button",
        "aria-label": `${r.name}, ${kindName(r.data)}${inUse ? ", in use" : ""}${isDef ? ", default" : ""}`,
        onclick: () => select(r.name), onkeydown: e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(r.name); } } },
        el("div", { class: "gc-art" }, c),
        el("div", { class: "gc-body" },
          el("div", { class: "gc-title" }, el("b", {}, r.name),
            inUse ? el("span", { class: "badge ok" }, "In use") : null, isDef ? el("span", { class: "badge def" }, "Default") : null,
            (r.meta || {}).source === "cad" ? el("span", { class: "badge cad" }, "CAD") : null),
          el("small", {}, kindName(r.data) + " · " + summary(r))));
      box.append(card);
      const v = new RigView(c, { id: "garage-" + r.name, interactive: false, chrome: false, tiny: true });
      v.setRig(cfgFor(r.data));
      v.setFrame({ key: "still", t: 0, pose: ZERO, mode: "idle" });
      cards[r.name] = v;
    }
    renderDetail();
  }
  function select(name) { sel = name; $$("#garageCards .gcard").forEach(c => c.classList.toggle("on", c.dataset.n === name)); renderDetail(); }

  function renderDetail() {
    const r = G && G.rigs.find(x => x.name === sel);
    const box = $("#garageDetail");
    if (!r) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    const inUse = r.name === G.current, isDef = r.name === G.default, m = r.meta || {};
    $("#gdName").textContent = r.name;
    $("#gdKind").textContent = kindName(r.data) + " · " + summary(r);
    const facts = [];
    if (m.source === "cad") facts.push(["Imported from", `${m.file || "a CAD model"} (${m.format || "STEP"}), ${m.imported || ""}`],
      ["Confidence", m.confidence != null ? Math.round(m.confidence * 100) + "%" : "—"]);
    for (const e of m.evidence || []) facts.push(["Found", e]);
    for (const w of m.warnings || []) facts.push(["Check", w]);
    if (r.data.rig === "sfx4" && m.source === "cad") facts.push(["Calibration", "Set from the model; confirm the measured values on the Rig page before arming"]);
    $("#gdFacts").innerHTML = facts.map(([k, v]) => `<span class="k">${k}</span><span class="v">${String(v).replace(/</g, "&lt;")}</span>`).join("")
      + `<span class="k">Travel</span><span class="v" id="gdTravel">…</span>`;
    const want = r.name;
    if (window.Styles) Styles.summary(r.name, tuneGame).then(s => { if (sel === want && $("#gdTravel")) $("#gdTravel").textContent = s.text; })
      .catch(e => { if ($("#gdTravel")) $("#gdTravel").textContent = e.message; });
    const armed = S && S.safety.state !== "off";
    $("#gdUse").disabled = inUse || armed;
    $("#gdUse").textContent = inUse ? "In use" : "Use this rig";
    $("#gdUse").title = armed ? "Disarm first" : "";
    $("#gdDefault").textContent = isDef ? "Default at start-up ✓" : "Make default";
    $("#gdDelete").disabled = r.name === "Default";
    $("#gdDemo").disabled = armed;
    if (!show) show = new RigView($("#gdCanvas"), { id: "showroom" });
    show.setRig(cfgFor(r.data));
    show.dirty = true;
  }

  /* the showroom follows whatever the engine is cueing, scaled by intensity: display only */
  function frame() {
    if (!G || page !== "garage") return;
    const demoTxt = S && S.replay ? "Stop the replay" : "Play the demo lap";
    if ($("#gdDemo").textContent !== demoTxt) $("#gdDemo").textContent = demoTxt;
    for (const v of Object.values(cards)) v.draw();
    if (!show || $("#garageDetail").classList.contains("hidden")) return;
    const pose = {};
    const k = S ? S.settings.intensity : 0.6;
    for (const a of AXES) pose[a] = S && S.fresh ? clamp((S.pose[a] || 0) * k, -1, 1) : 0;
    const label = !S ? "NO CONNECTION" : S.fresh ? `SHOWROOM · ${S.game === "replay" ? "REPLAY" : S.game === "test" ? "TEST MOTION" : (S.game_name || "LIVE").toUpperCase()} · DISPLAY ONLY` : "SHOWROOM · NO DATA · NEUTRAL";
    show.setFrame({ key: "show:" + sel, t: S ? S.t : 0, pose, mode: "show", tone: S && S.fresh ? "info" : "idle", label, g: liveG(),
      sub: "Cue from the engine at your intensity, shown on this rig's geometry. Nothing is sent." });
    show.draw();
  }

  async function act2(kind, value, msg) {
    try { G = Object.assign(G, await act(kind, value)); await load(); if (msg) toast(msg, "ok"); } catch (_) { /* act showed it */ }
  }
  function bind() {
    $("#gdUse").onclick = () => useRig(sel);
    $("#gdDefault").onclick = () => act2("rig_default", sel === G.default ? "" : sel, sel === G.default ? "No default rig: Vektor keeps the last one." : `${sel} loads when Vektor starts.`);
    $("#gdDelete").onclick = () => {
      const b = $("#gdDelete");
      if (b.dataset.confirm !== sel) {
        b.dataset.confirm = sel; b.textContent = `Delete "${sel}"?`;
        clearTimeout(b._t); b._t = setTimeout(() => { delete b.dataset.confirm; b.textContent = "Delete"; }, 3000); return;
      }
      delete b.dataset.confirm; b.textContent = "Delete";
      act2("rig_profile_delete", sel, "Rig deleted.");
    };
    $("#gdStyles").onclick = () => window.Styles && Styles.open(sel);
    $("#gdDemo").onclick = async () => {
      if (!S || S.safety.state !== "off") return toast("Disarm first: the demo lap is for watching.", "warn");
      try {
        if (S.replay) { await act("replay", null); return; }
        const name = (await post("/api/demo_lap", {})).result;
        await act("replay", { name });
        toast("Playing the demo lap (made up, not from a game). The showroom rig follows it; nothing is sent while disarmed.", "info", 7000);
      } catch (e) { toast(e.message, "error"); }
    };
    $("#gdRename").onclick = () => {
      const n = prompt("New name for " + sel, sel);
      if (n && n.trim() && n.trim() !== sel) act2("rig_profile_rename", { old: sel, new: n.trim() }, "Renamed.").then(() => { sel = n.trim(); });
    };
    $("#gdExport").onclick = () => {
      const r = G.rigs.find(x => x.name === sel);
      const blob = new Blob([JSON.stringify({ format: "vektor-rig", version: 1, name: r.name, data: r.data, meta: r.meta }, null, 2)], { type: "application/json" });
      const a = el("a", { href: URL.createObjectURL(blob), download: r.name.replace(/[^\w\- ]+/g, "_") + ".vektor-rig.json" });
      document.body.append(a); a.click(); a.remove();
    };
    $("#cadImport").onclick = () => $("#cadFile").click();
    $("#cadFile").onchange = e => { const f = e.target.files[0]; e.target.value = ""; if (f) upload(f); };
    $("#cadCancel").onclick = closeModal;
    $("#cadSave").onclick = () => saveImport(false);
    $("#cadSaveUse").onclick = () => saveImport(true);
    $("#cadStroke").oninput = previewImport;
  }

  async function upload(file) {
    if (file.size > 400 * 1024 * 1024) return toast("Pick a model under 400 MB. Export only the rig, not the whole room.", "error");
    const t = el("div", { class: "toast info" }, `Reading ${file.name}…`);
    $("#toasts").append(t);
    try {
      const r = await fetch("/api/cad/import?name=" + encodeURIComponent(file.name), { method: "POST",
        headers: { "Content-Type": "application/octet-stream", "X-Vektor": "1" }, body: file });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || j.ok === false) throw new Error(j.error || r.statusText);
      openReview(j.result, file.name);
    } catch (e) { toast(e.message, "error", 8000); }
    finally { t.remove(); }
  }

  function openReview(p, fname) {
    pending = { p, option: 0, fname };
    const m = $("#cadModal");
    m.classList.remove("hidden");
    $("#cadTitle").textContent = p.ok ? `Found: ${p.summary.type}` : "Couldn't recognise this rig";
    $("#cadErr").textContent = p.ok ? "" : p.error;
    $("#cadErr").classList.toggle("hidden", p.ok);
    $("#cadBody").classList.toggle("hidden", !p.ok);
    $("#cadSave").disabled = $("#cadSaveUse").disabled = !p.ok;
    // nothing to save when it wasn't recognised: show only Cancel (renamed Close) and no empty badge
    $("#cadSave").classList.toggle("hidden", !p.ok); $("#cadSaveUse").classList.toggle("hidden", !p.ok);
    $("#cadConf").classList.toggle("hidden", !p.ok);
    $("#cadCancel").textContent = p.ok ? "Cancel" : "Close";
    if (!p.ok) { $("#cadFound").textContent = p.found && p.found.length ? "Biggest parts in the model: " + p.found.join(", ") : ""; return; }
    $("#cadFound").textContent = "";
    $("#cadConf").textContent = Math.round(p.confidence * 100) + "% sure";
    $("#cadConf").className = "badge " + (p.confidence >= 0.8 ? "ok" : "");
    const rows = Object.entries(p.summary).filter(([k, v]) => v != null && k !== "type").map(([k, v]) =>
      `<span class="k">${k.replace(/_mm$/, "").replace(/_/g, " ")}</span><span class="v">${v}${/_mm$/.test(k) ? " mm" : ""}</span>`);
    rows.push(`<span class="k">file</span><span class="v">${p.source.file} · ${p.source.format}, ${p.source.occurrences} parts</span>`);
    $("#cadFacts").innerHTML = rows.join("");
    $("#cadEvidence").innerHTML = [...p.evidence.map(x => `<li>${x}</li>`), ...p.warnings.map(x => `<li class="warn">${x}</li>`)].join("");
    const fw = $("#cadForward"); fw.innerHTML = "";
    p.forward_options.forEach((o, i) => fw.append(el("button", { type: "button", class: i === 0 ? "on" : "", "data-i": i,
      onclick: () => { pending.option = i; $$("#cadForward button").forEach(b => b.classList.toggle("on", +b.dataset.i === i)); previewImport(); } },
      p.kind === "sfx4" || p.kind === "upper" ? (i === 0 ? "As modelled" : "Turned round") : `Option ${i + 1} (${Math.round(o.deg)}°)`)));
    const KIND = { upper: "upper rig", platform: "platform top", motion: "moves the rig", base: "base" };
    const parts = $("#cadParts"); parts.innerHTML = "";
    for (const g of p.groups || []) {
      const cb = el("input", { type: "checkbox", "data-g": g.id, onchange: () => previewImport() });
      cb.checked = g.kind === "upper";
      parts.append(el("label", { class: "part-row", title: g.name }, cb, el("span", {}, g.name),
        el("small", {}, `${g.parts} part${g.parts === 1 ? "" : "s"} · ${KIND[g.kind] || g.kind}${g.screens ? " · monitors" : ""}`)));
    }
    $("#cadStrokeRow").classList.toggle("hidden", p.kind !== "sfx4");
    // an upper rig on its own goes onto one of your rigs; nothing else about that rig changes
    const only = p.kind === "upper";
    $("#cadTargetRow").classList.toggle("hidden", !only);
    $("#cadNameRow").classList.toggle("hidden", only);
    $("#cadSaveUse").classList.toggle("hidden", only);
    $("#cadSave").textContent = only ? "Put it on this rig" : "Save to Garage";
    $("#cadSaveNote").textContent = only
      ? "The rig keeps its own legs or actuators and where the upper rig sits on them; only the upper rig's model, size and centre of mass change. Display only: motion isn't affected."
      : "Saving adds the rig to your Garage. It isn't used until you pick it. An SFX4 rig starts uncalibrated: confirm its numbers on the Rig page before arming.";
    if (only) {
      const t = $("#cadTarget"); t.innerHTML = "";
      for (const r of (G && G.rigs) || []) t.append(el("option", { value: r.name }, r.name + (r.name === G.current ? " (in use)" : "")));
      t.value = (G && G.current) || "";
      t.onchange = previewImport;
    }
    $("#cadStroke").value = p.stroke || 100;
    $("#cadName").value = fname.replace(/\.[^.]+$/, "").replace(/\.vektor-cad$/, "").replace(/[^\w \-.()']/g, " ").trim().slice(0, 40) || "Imported rig";
    $("#cadSaveUse").disabled = S && S.safety.state !== "off";
    if (!previewView) previewView = new RigView($("#cadCanvas"), { id: "cadpreview" });
    previewImport();
  }
  /* The upper rig from the ticked groups, measured the same way the server does when it saves. */
  function upperFrom(o) {
    const ms = $$("#cadParts input:checked").map(i => (o.parts_at || {})[i.dataset.g]).filter(m => m && m.vol > 0);
    if (!ms.length) return null;
    const lo = [0, 1, 2].map(i => Math.min(...ms.map(m => m.lo[i]))), hi = [0, 1, 2].map(i => Math.max(...ms.map(m => m.hi[i])));
    const vol = ms.reduce((s, m) => s + m.vol, 0), com = [0, 1, 2].map(i => ms.reduce((s, m) => s + m.vol * m.c[i], 0) / vol);
    const fwd = (lo[2] + hi[2]) / 2, side = (lo[0] + hi[0]) / 2, r1 = v => Math.round(v * 10) / 10;
    return { length: r1(hi[2] - lo[2]), width: r1(hi[0] - lo[0]), forward: r1(fwd), side: r1(side), height: r1(Math.max(0, lo[1])),
      com_forward: r1(com[2] - fwd), com_side: r1(com[0] - side), com_height: r1(Math.max(0, com[1] - lo[1])), mount: "model", com_from: "model" };
  }
  /* The upper rig part by part from the ticked groups (vektor/cad/upper.py assemble()): positions from the
     middle and bottom of its frame, the frame's size, and the cockpit placed on that frame. */
  function modelFrom(o) {
    const ticked = $$("#cadParts input:checked").map(i => i.dataset.g);
    const items = ticked.flatMap(g => (o.model_at || {})[g] || []);
    if (!items.length) return null;
    const box = it => {
      if (it.t === "bar") {
        const d = it.b.map((x, i) => x - it.a[i]), n = Math.hypot(...d) || 1, ax = d.map(x => x / n), u = it.u;
        const v = [ax[1] * u[2] - ax[2] * u[1], ax[2] * u[0] - ax[0] * u[2], ax[0] * u[1] - ax[1] * u[0]];
        const e = [0, 1, 2].map(i => Math.abs(u[i]) * it.w / 2 + Math.abs(v[i]) * it.h / 2);
        return [[0, 1, 2].map(i => Math.min(it.a[i], it.b[i]) - e[i]), [0, 1, 2].map(i => Math.max(it.a[i], it.b[i]) + e[i])];
      }
      const e = [0, 1, 2].map(i => it.ax.reduce((s, a, j) => s + Math.abs(a[i]) * it.half[j], 0));
      return [it.c.map((v, i) => v - e[i]), it.c.map((v, i) => v + e[i])];
    };
    let frame = o.extrusion ? items.filter(it => it.t === "bar" && it.g !== "screens") : [];
    if (!frame.length) frame = items.filter(it => it.g !== "screens");
    if (!frame.length) frame = items;
    const bs = frame.map(box), lo = [0, 1, 2].map(i => Math.min(...bs.map(b => b[0][i]))), hi = [0, 1, 2].map(i => Math.max(...bs.map(b => b[1][i])));
    const ref = [(lo[0] + hi[0]) / 2, lo[1], (lo[2] + hi[2]) / 2], sh = v => [v[0] - ref[0], v[1] - ref[1], v[2] - ref[2]];
    return { v: 1, name: pending.fname, extrusion: !!o.extrusion, ref, screens: items.some(it => it.g === "screens"),
      size: { length: hi[2] - lo[2], width: hi[0] - lo[0], height: hi[1] - lo[1] },
      items: items.map(it => Object.assign({}, it, it.a ? { a: sh(it.a), b: sh(it.b) } : {}, it.c ? { c: sh(it.c) } : {})) };
  }
  function withModel(up, m) {
    if (!up || !m) return up;
    const com = [up.side + up.com_side, up.height + up.com_height, up.forward + up.com_forward];
    const h = Math.max(0, m.ref[1]);
    return Object.assign({}, up, { length: m.size.length, width: m.size.width, forward: m.ref[2], side: m.ref[0], height: h,
      com_forward: com[2] - m.ref[2], com_side: com[0] - m.ref[0], com_height: Math.max(0, com[1] - h), model: m });
  }
  function previewImport() {
    if (!pending || !pending.p.ok || !previewView) return;
    const p = pending.p, o = p.forward_options[pending.option];
    const m = modelFrom(o), up = withModel(upperFrom(o), m), mm = v => `${Math.abs(Math.round(v))} mm`;
    $("#cadUpper").textContent = up
      ? `${Math.round(up.length)} × ${Math.round(up.width)} mm, its centre ${mm(up.forward)} ${up.forward >= 0 ? "ahead of" : "behind"} the platform's centre. ` +
        `Centre of mass about ${mm(up.com_forward)} ${up.com_forward >= 0 ? "ahead of" : "behind"} its middle and ${mm(up.com_height)} up, estimated from the parts' sizes. ` +
        "Saved as placed in the model; you can edit it or centre it on the centre of mass on the Rig page."
      : "No upper rig ticked. Vektor will use the Rig page numbers, or centre the upper rig on a centre of mass you enter there.";
    let cfg;
    if (p.kind === "upper") {
      const r = G && G.rigs.find(x => x.name === $("#cadTarget").value);
      if (!r) return;
      const d = JSON.parse(JSON.stringify(r.data)), key = d.rig === "sfx4" ? "sfx4_layout" : "hex_layout";
      d[key] = d[key] || {};
      const ck = Object.assign({}, d[key].cockpit || {});
      if (up) Object.assign(ck, { length: up.length, width: up.width, model: m });
      d[key].cockpit = ck;
      cfg = cfgFor(d);
      $("#cadUpper").textContent = up ? `${Math.round(up.length)} × ${Math.round(up.width)} mm${m && m.extrusion ? ", aluminium profile" : ""}${m && m.screens ? ", with monitors" : ""}. ` +
        "It sits where this rig's upper rig sits now; move it on the Rig page." : "Tick the parts that make up the upper rig.";
    } else if (p.kind === "sfx4") {
      const stroke = Math.max(10, Math.min(500, +$("#cadStroke").value || 100));
      cfg = cfgFor({ rig: "sfx4", sfx4_layout: up ? { ...o.sfx4_layout, cockpit: up } : o.sfx4_layout, sfx4_config: { travel: stroke, center: stroke / 2, margin: Math.max(1, stroke * 0.05) } });
    } else {
      // no upper rig in the model: the standard one, scaled down for a desktop-size platform (as saving does)
      const k = Math.min(1, Math.max(0.15, ((o.fit && o.fit.rod_length) || 320) / 320));
      const std = { length: 1360 * k, width: 605 * k, forward: 290 * k, side: 0 };
      cfg = cfgFor({ rig: "knauf6", hex_layout: { preset: "imported", legs: o.legs, cockpit: up || (k < 0.8 ? std : undefined) } });
    }
    previewView.setRig(cfg);
    previewView.setFrame({ key: "cad", t: 0, pose: ZERO, mode: "idle", tone: "info", label: "IMPORT PREVIEW · CHECK THE FRONT ARROW" });
    previewView.dirty = true;
  }
  function closeModal() { $("#cadModal").classList.add("hidden"); pending = null; }
  async function saveImport(use) {
    const name = $("#cadName").value.trim();
    if (!name && pending.p.kind !== "upper") return toast("Give the rig a name.", "warn");
    try {
      const only = pending.p.kind === "upper", target = $("#cadTarget").value;
      await post("/api/cad/save", { id: pending.p.id, option: pending.option, name, stroke: +$("#cadStroke").value, target,
        upper_groups: $$("#cadParts input:checked").map(i => i.dataset.g) });
      if (only) {
        closeModal(); sel = target; await load();
        if (typeof resetRigForms === "function") resetRigForms();
        return toast(`The upper rig is on ${target} now.`, "ok");
      }
      closeModal(); sel = name; await load();
      if (use) await useRig(name); else toast(`${name} saved to the Garage.`, "ok");
    } catch (e) { toast(e.message, "error", 7000); }
  }

  function tick() { offerDefault(); if (previewView && pending) previewView.draw(); frame(); requestAnimationFrame(tick); }
  window.Garage = { build() { bind(); requestAnimationFrame(tick); }, show: load, refresh: () => G && renderDetail(), use: useRig };
})();
