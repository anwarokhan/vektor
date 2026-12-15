"use strict";
/* Live values you can choose to show on the Drive page, the in-game HUD and the stream view.
   Each reads the engine snapshot (S), the session summary (sess) and the rig's physical pose (P). Display only. */
(function () {
  const M = window.RigMath;
  const fresh = S => S && S.fresh && S.sample;
  const ses = x => x && (x.live || x.last);
  const peak = (x, a) => { const s = ses(x); return s && s.peak && s.peak[a] ? s.peak[a].value : null; };
  const clock = s => { if (s == null) return null; const m = Math.floor(s / 60), r = Math.round(s % 60); return `${m}:${String(r).padStart(2, "0")}`; };

  /* id, label, unit, read(S, sess, P), decimals, signed, group */
  const LIST = [
    ["speed", "Speed", "km/h", S => (fresh(S) ? S.sample.speed * 3.6 : null), 0, false, "Car"],
    ["g_long", "Longitudinal g", "g", S => (fresh(S) ? S.sample.surge_g : null), 2, true, "Car"],
    ["g_lat", "Lateral g", "g", S => (fresh(S) ? S.sample.sway_g : null), 2, true, "Car"],
    ["g_vert", "Vertical g", "g", S => (fresh(S) ? S.sample.heave_g : null), 2, true, "Car"],
    ["g_total", "Total g", "g", S => (fresh(S) ? Math.hypot(S.sample.surge_g, S.sample.sway_g) : null), 2, false, "Car"],
    ["rig_pitch", "Rig pitch", "°", (S, x, P) => P && P.pitch, 1, true, "Rig"],
    ["rig_roll", "Rig roll", "°", (S, x, P) => P && P.roll, 1, true, "Rig"],
    ["rig_heave", "Rig heave", "mm", (S, x, P) => P && P.heave, 1, true, "Rig"],
    ["rig_yaw", "Rig yaw", "°", (S, x, P) => P && P.yaw, 1, true, "Rig"],
    ["rig_surge", "Rig surge", "mm", (S, x, P) => P && P.surge, 1, true, "Rig"],
    ["rig_sway", "Rig sway", "mm", (S, x, P) => P && P.sway, 1, true, "Rig"],
    ["out_pitch", "Pitch output", "%", S => (S ? S.out.pitch * 100 : null), 0, true, "Rig"],
    ["out_roll", "Roll output", "%", S => (S ? S.out.roll * 100 : null), 0, true, "Rig"],
    ["out_heave", "Heave output", "%", S => (S ? S.out.heave * 100 : null), 0, true, "Rig"],
    ["s_top", "Top speed", "km/h", (S, x) => ses(x) && ses(x).top_speed_kmh, 0, false, "Session"],
    ["s_brake", "Hardest braking", "g", (S, x) => ses(x) && ses(x).g.brake, 2, false, "Session"],
    ["s_accel", "Hardest acceleration", "g", (S, x) => ses(x) && ses(x).g.accel, 2, false, "Session"],
    ["s_lat", "Hardest cornering", "g", (S, x) => ses(x) && ses(x).g.lat, 2, false, "Session"],
    ["s_vert", "Biggest bump", "g", (S, x) => ses(x) && ses(x).g.vert, 2, false, "Session"],
    ["s_pitch", "Max rig pitch", "°", (S, x) => peak(x, "pitch"), 1, false, "Session"],
    ["s_roll", "Max rig roll", "°", (S, x) => peak(x, "roll"), 1, false, "Session"],
    ["s_heave", "Max rig heave", "mm", (S, x) => peak(x, "heave"), 1, false, "Session"],
    ["s_full", "Time near full range", "%", (S, x) => ses(x) && ses(x).near_full_pct, 1, false, "Session"],
    ["s_time", "Session time", "", (S, x) => ses(x) && clock(ses(x).duration_s), null, false, "Session"],
    ["s_dist", "Distance", "km", (S, x) => ses(x) && ses(x).distance_km, 2, false, "Session"],
    ["state", "Rig state", "", S => S && ({ off: "Disarmed", arming: "Arming", live: "Live", parked: "Parked", ending: "Parking" }[S.safety.state] || S.safety.state), null, false, "Vektor"],
    ["intensity", "Intensity", "%", S => S && S.settings.intensity * 100, 0, false, "Vektor"],
    ["rate", "Telemetry rate", "Hz", S => { const f = S && S.game && S.sources.feeds[S.game]; return f && S.fresh ? f.rate : null; }, 0, false, "Vektor"],
    ["game", "Game", "", S => S && (S.game_name || "—"), null, false, "Vektor"],
  ];
  const BY = Object.fromEntries(LIST.map(v => [v[0], v]));

  /* The pose the visualizer shows: armed, the output; disarmed with data, what the rig would do; else neutral. */
  function shownPose(S) {
    if (!S) return null;
    const armed = ["arming", "live", "parked", "ending"].includes(S.safety.state);
    return armed ? S.out : S.fresh ? (S.target || S.out) : { surge: 0, sway: 0, heave: 0, pitch: 0, roll: 0, yaw: 0 };
  }
  function physical(S, pose) {
    if (!S || !M || !pose) return null;
    try {
      if (S.rig.kind === "sfx4") {
        const r = M.sfx4Pose(pose, S.rig.config || {}, S.sfx4_spacing);
        return r ? r.phys : null;
      }
      return M.knaufPose(pose, { order: S.rig.order || M.AXES, use: S.rig.use || {}, invert: S.rig.invert || {} }).phys;
    } catch (_) { return null; }
  }
  function read(id, S, sess, P) {
    const v = BY[id];
    if (!v) return { label: id, text: "—", unit: "" };
    let x = null;
    try { x = v[3](S, sess, P); } catch (_) { x = null; }
    let text;
    if (x == null || (typeof x === "number" && !isFinite(x))) text = "—";
    else if (typeof x === "string") text = x;
    else text = (v[5] && x > 0 ? "+" : "") + (v[5] && x < 0 ? "−" : "") + Math.abs(x).toFixed(v[4] == null ? 0 : v[4]);
    return { label: v[1], text, unit: v[2], group: v[6] };
  }
  window.VkValues = { LIST, BY, read, shownPose, physical,
    DEFAULT: ["speed", "g_long", "g_lat", "rig_pitch", "rig_roll", "rig_heave", "s_brake", "s_lat"] };
})();
