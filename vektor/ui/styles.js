"use strict";
/* Styles: about twenty ways a game can feel, each tailored to the rig's own travel (see core/tailor.py).
   Picking one shows what would change; nothing is saved until you apply it, applying is only offered while
   disarmed, and the last profile can be put back with Undo. Previewing a Garage rig that isn't in use can't
   apply anything: the profiles belong to the rig in use. */
(function () {
  const FIELD = { gain: "Strength", sustained: "Acceleration feel", onset: "Onset punch", terrain: "Road angle", bumps: "Bumps",
    road: "Road texture", smoothing: "Smoothing", washout: "Return to centre", limit: "Range limit", deadband: "Dead zone", response: "Soft centre" };
  const UNIT = { heave: "mm", pitch: "°", roll: "°", surge: "cm", sway: "cm", yaw: "°" };
  let cat = null, pick = null, forRig = "", undo = null;

  const pct = v => Math.round(v * 100) + "%";
  function reachChips(rep, axes) {
    return axes.filter(a => rep.reach[a] != null && rep.reach[a] > 0).map(a => {
      const v = rep.reach[a], u = (rep.units || {})[a] || UNIT[a];
      return `<span class="st-chip"><small>${AXIS_LABEL[a]}</small> ±${v < 10 ? v.toFixed(1) : Math.round(v)}${u === "°" ? "°" : " " + u}</span>`;
    }).join("");
  }
  function character(p, axes) {
    const on = axes.filter(a => p.axes[a].enabled);
    const avg = k => on.reduce((s, a) => s + p.axes[a][k], 0) / Math.max(1, on.length);
    return [["Strength", Math.min(1, p.overall / 1.5)], ["Punch", avg("onset")], ["Softness", avg("smoothing")]]
      .map(([k, v]) => `<span class="st-bar"><small>${k}</small><i style="--v:${(v * 100).toFixed(0)}%"></i></span>`).join("");
  }
  function changes(from, to, axes) {
    const out = [];
    if (Math.abs(from.overall - to.overall) > 0.004) out.push(["Overall strength", pct(from.overall), pct(to.overall), Math.abs(from.overall - to.overall)]);
    for (const a of axes) {
      const f = from.axes[a], t = to.axes[a];
      if (f.enabled !== t.enabled) out.push([`${AXIS_LABEL[a]}`, f.enabled ? "on" : "off", t.enabled ? "on" : "off", 2]);
      for (const k of Object.keys(FIELD)) if (Math.abs((f[k] || 0) - (t[k] || 0)) > 0.004)
        out.push([`${AXIS_LABEL[a]} · ${FIELD[k]}`, pct(f[k]), pct(t[k]), Math.abs(f[k] - t[k]) + (k === "limit" ? 0.5 : 0)]);
    }
    return out.sort((x, y) => y[3] - x[3]);
  }
  const rigAxes = () => (S && S.rig.axes) || AXES;
  const inUse = () => !forRig || (S && forRig === S.rig_profile);

  async function open(rigName) {
    forRig = rigName || "";
    const m = $("#styleModal");
    m.classList.remove("hidden");
    $("#stTitle").textContent = `Styles for ${META.games[tuneGame].name}`;
    $("#stRig").textContent = "Working out what your rig can do…";
    $("#stGrid").innerHTML = ""; $("#stDetail").classList.add("hidden");
    try {
      cat = await api(`/api/styles?game=${encodeURIComponent(tuneGame)}${forRig ? "&rig=" + encodeURIComponent(forRig) : ""}`);
    } catch (e) { $("#stRig").textContent = e.message; return; }
    const who = forRig || (S && S.rig_profile) || "your rig";
    $("#stRig").textContent = `Tailored to ${who}. ${cat.rig.text}` + (inUse() ? "" : " This rig isn't in use, so you can look but not apply.");
    const axes = cat.rig.kind === "sfx4" ? ["heave", "pitch", "roll"] : AXES;
    const grid = $("#stGrid");
    for (const s of cat.styles) {
      grid.append(el("button", { type: "button", class: "st-card", "data-id": s.id, onclick: () => select(s.id) },
        el("b", {}, s.name), el("small", {}, s.blurb),
        el("div", { class: "st-chars", html: character(s.profile, axes) }),
        el("div", { class: "st-chips", html: reachChips(s.report, axes) })));
    }
    select(cat.styles.find(s => PROFILE && PROFILE.preset === "s:" + s.id) ? PROFILE.preset.slice(2) : "balanced");
  }
  function select(id) {
    pick = cat.styles.find(s => s.id === id) || cat.styles[0];
    $$("#stGrid .st-card").forEach(c => c.classList.toggle("on", c.dataset.id === pick.id));
    show(pick.name, pick.profile, pick.report);
  }
  function show(name, prof, rep) {
    const d = $("#stDetail");
    d.classList.remove("hidden");
    $("#stName").textContent = name;
    const axes = rigAxes().filter(a => (cat.rig.kind === "sfx4" ? ["heave", "pitch", "roll"] : AXES).includes(a));
    const ch = PROFILE ? changes(PROFILE, prof, axes) : [];
    $("#stChanges").innerHTML = ch.length
      ? ch.slice(0, 14).map(([k, a, b]) => `<li><span>${k}</span><s>${a}</s><b>${b}</b></li>`).join("") + (ch.length > 14 ? `<li class="more">and ${ch.length - 14} more</li>` : "")
      : "<li class='more'>Same as your current profile.</li>";
    $("#stNote").textContent = rep.note || "";
    const armed = S && S.safety.state !== "off";
    const b = $("#stApply");
    b.disabled = armed || !inUse();
    b.textContent = `Apply to ${META.games[tuneGame].name.replace(/:.*/, "")}`;
    b.title = armed ? "Disarm first" : inUse() ? "" : "Use this rig in the Garage first";
    $("#stFit").disabled = armed || !inUse();
    pick = Object.assign({}, pick || {}, { profile: prof, name });
  }
  async function apply() {
    if (!pick || (S && S.safety.state !== "off") || !inUse()) return;
    undo = { game: tuneGame, profile: JSON.parse(JSON.stringify(PROFILE)) };
    try {
      const r = await post("/api/profile", { game: tuneGame, profile: pick.profile });
      PROFILE = r.profile; renderProfile();
      $("#styleModal").classList.add("hidden");
      $("#undoStyle").classList.remove("hidden");
      toast(`${pick.name} applied to ${META.games[tuneGame].name}.`, "ok");
    } catch (e) { toast(e.message, "error"); }
  }
  async function fitCurrent() {
    try {
      const r = await post("/api/tailor", { game: tuneGame, profile: PROFILE });
      $$("#stGrid .st-card").forEach(c => c.classList.remove("on"));
      show("Your tuning, fitted to this rig", r.result.profile, r.result.report);
    } catch (e) { toast(e.message, "error"); }
  }
  async function doUndo() {
    if (!undo) return;
    if (S && S.safety.state !== "off") return toast("Disarm first.", "warn");
    try {
      const r = await post("/api/profile", undo);
      if (undo.game === tuneGame) { PROFILE = r.profile; renderProfile(); }
      toast("Put the previous profile back.", "ok");
    } catch (e) { toast(e.message, "error"); }
    undo = null; $("#undoStyle").classList.add("hidden");
  }
  window.Styles = {
    build() {
      $("#openStyles").onclick = () => open("");
      $("#stClose").onclick = () => $("#styleModal").classList.add("hidden");
      $("#stApply").onclick = apply;
      $("#stFit").onclick = fitCurrent;
      $("#undoStyle").onclick = doUndo;
    },
    open,
    summary: async (rig, game) => (await api(`/api/styles?game=${encodeURIComponent(game || "ac")}&rig=${encodeURIComponent(rig)}`)).rig,
  };
})();
