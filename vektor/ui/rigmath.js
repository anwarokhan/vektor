"use strict";
/* Vektor display maths. Turns a normalized pose (each axis -1..1) into what the rig would do, in mm and
   degrees, for drawing only. Nothing here talks to the engine or sends anything.

   Mirrors vektor/rigs/sfx4.py device_pose(), sfx4_protocol.py corners(), hexapod6.py lanes() and
   lane_to_unit(), and rigs_config.py hex_legs(). tests/test_rigmath.py checks the two agree.

   World space for drawing: x = driver's right, y = forward, z = up, millimetres.
   Vektor's stored geometry uses X = driver's left, Y = up, Z = forward; toWorld() converts. */
(function (root) {
  const AXES = ["surge", "sway", "heave", "pitch", "roll", "yaw"];
  const D2R = Math.PI / 180;
  const clamp = (x, a, b) => (x < a ? a : x > b ? b : x);
  const num = x => (typeof x === "number" && Number.isFinite(x) ? x : 0);

  /* ---------------------------------------------------------------- vectors */
  const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const scl = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const len = a => Math.hypot(a[0], a[1], a[2]);
  const norm = a => { const l = len(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
  const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
  const toWorld = P => [-P[0], P[2], P[1]];            // Vektor (X left, Y up, Z fwd) -> world (x right, y fwd, z up)

  /* ---------------------------------------------------------------- platform transform
     Rotation order: pitch about x (front up for +), then roll about y (right side up for +), then yaw about
     z (nose to the right for +), all about the pivot; then the translation. */
  function rotation(pitchDeg, rollDeg, yawDeg) {
    const P = num(pitchDeg) * D2R, R = num(rollDeg) * D2R, Y = -num(yawDeg) * D2R;
    const cp = Math.cos(P), sp = Math.sin(P), cr = Math.cos(R), sr = Math.sin(R), cy = Math.cos(Y), sy = Math.sin(Y);
    const Rx = [[1, 0, 0], [0, cp, -sp], [0, sp, cp]];
    const Ry = [[cr, 0, -sr], [0, 1, 0], [sr, 0, cr]];
    const Rz = [[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]];
    return mul(Rz, mul(Ry, Rx));
  }
  function mul(A, B) {
    const C = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
    for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) C[i][j] = A[i][0] * B[0][j] + A[i][1] * B[1][j] + A[i][2] * B[2][j];
    return C;
  }
  const apply = (M, v) => [M[0][0] * v[0] + M[0][1] * v[1] + M[0][2] * v[2], M[1][0] * v[0] + M[1][1] * v[1] + M[1][2] * v[2],
    M[2][0] * v[0] + M[2][1] * v[1] + M[2][2] * v[2]];

  /* A rigid platform pose in physical units: {surge, sway, heave} mm, {pitch, roll, yaw} degrees. */
  function transform(phys, pivot) {
    const M = rotation(phys.pitch, phys.roll, phys.yaw), t = [num(phys.sway), num(phys.surge), num(phys.heave)];
    return { M, pivot, t, at: p => add(add(apply(M, sub(p, pivot)), pivot), t), dir: v => apply(M, v) };
  }

  /* ---------------------------------------------------------------- SFX4 */
  function sfx4Device(pose, c) {          // sfx4.py device_pose()
    const ax = (name, limit) => clamp(num(pose[name]), -1, 1) * num(limit) * 0.99999;
    return { heave: ax("heave", c.heave), roll: ax("roll", c.roll), pitch: ax("pitch", c.pitch) };
  }
  function sfx4Corners(c, h, roll, pitch) {    // sfx4_protocol.py corners(), without the validation raise
    if (!c || !(c.travel > 0) || !(c.length > 0) || !(c.width > 0)) return null;
    const r = c.width / 2 * Math.tan(roll * D2R), p = c.length / 2 * Math.tan(pitch * D2R);
    const delta = [h + p - r, h + p + r, h - p - r, h - p + r];         // FL FR RL RR
    let scale = 1;
    for (const d of delta) {
      if (d > 0) scale = Math.min(scale, (c.travel - c.margin - c.center) / d);
      if (d < 0) scale = Math.min(scale, (c.margin - c.center) / d);
    }
    return { positions: delta.map(d => c.center + d * scale), scale };
  }
  /* What the SFX4 would do for a pose: device values, actuator lengths and the physical platform pose
     (heave mm, pitch and roll degrees) those lengths produce on this layout. */
  function sfx4Pose(pose, cfg, spacing) {
    const dev = sfx4Device(pose, cfg);
    const cor = sfx4Corners(cfg, dev.heave, dev.roll, dev.pitch);
    if (!cor) return null;
    const [fl, fr, rl, rr] = cor.positions.map(x => x - cfg.center);
    const L = spacing && spacing.length > 0 ? spacing.length : cfg.length, W = spacing && spacing.width > 0 ? spacing.width : cfg.width;
    const phys = {
      heave: (fl + fr + rl + rr) / 4,
      pitch: Math.atan2(((fl + fr) - (rl + rr)) / 2, L) / D2R,
      roll: Math.atan2(((fr + rr) - (fl + rl)) / 2, W) / D2R,
      surge: 0, sway: 0, yaw: 0,
    };
    return { device: dev, actuators: cor.positions, scale: cor.scale, phys };
  }

  /* ---------------------------------------------------------------- 6DOF (stock open-source controller firmware) */
  const LANE_MAX = 4094;
  const FIRMWARE_RANGE = { surge: 8, sway: 8, heave: 7, pitch: 30, roll: 30, yaw: 30 };    // cm and degrees
  const laneValue = v => Math.round((clamp(v, -1, 1) + 1) * LANE_MAX / 2);
  const laneToUnit = (raw, axis) => raw * (2 * FIRMWARE_RANGE[axis]) / LANE_MAX - FIRMWARE_RANGE[axis];
  function knaufLanes(pose, k) {
    return k.order.map(axis => {
      let v = num(pose[axis]);
      if (k.invert && k.invert[axis]) v = -v;
      const share = num(k.use[axis]) / FIRMWARE_RANGE[axis];
      return laneValue(clamp(v, -1, 1) * share);
    });
  }
  /* Firmware units per axis after the lane round trip, plus the same pose in mm and degrees. The stock
     firmware's own inverse kinematics are not modelled; this is the pose it is asked for. */
  function knaufPose(pose, k) {
    const lanes = knaufLanes(pose, k), device = {};
    k.order.forEach((axis, i) => { device[axis] = laneToUnit(lanes[i], axis); });
    const phys = { surge: device.surge * 10, sway: device.sway * 10, heave: device.heave * 10,
      pitch: device.pitch, roll: device.roll, yaw: device.yaw };
    return { lanes, device, phys };
  }

  /* ---------------------------------------------------------------- hexapod legs */
  function hexLegs(p) {                 // rigs_config.py hex_legs(), Vektor frame (mm)
    const out = [], rotary = (p.type || "rotary") === "rotary", armSign = (p.arm_dir || "out") === "out" ? 1 : -1;
    for (let k = 0; k < 3; k++) {
      const phi = (p.rotation + 120 * k) * D2R, perp = [Math.cos(phi), 0, -Math.sin(phi)];
      for (const s of [-1, 1]) {
        const b = phi + s * p.base_angle * D2R;
        const piv = [p.base_radius * Math.sin(b), p.pivot_height, p.base_radius * Math.cos(b)];
        const low = rotary ? piv.map((x, i) => x + s * armSign * p.arm_length * perp[i]) : piv.slice();
        const g = phi + s * p.top_angle * D2R;
        const up = [p.top_radius * Math.sin(g), 0, p.top_radius * Math.cos(g)];
        const horiz = Math.hypot(up[0] - low[0], up[2] - low[2]);
        const reach = horiz < p.rod_length;
        up[1] = low[1] + Math.sqrt(Math.max(0, p.rod_length ** 2 - horiz ** 2));
        out.push({ rotary, reach, pivot: piv, axis: rotary ? [Math.sin(phi), 0, Math.cos(phi)] : null, lower: low, upper: up,
          arm_len: rotary ? p.arm_length : 0, rod_len: p.rod_length });
      }
    }
    const top = Math.min(...out.map(L => L.upper[1]));
    out.forEach(L => { L.upper[1] = top; });
    return out;
  }

  /* Prepare a leg (Vektor frame) for solving in world space. A rotary leg keeps any offset of its rod end
     along the shaft (CAD joints are rarely in the arm's mid-plane). */
  function prepLeg(L) {
    const pv = toWorld(L.pivot), lo = toWorld(L.lower), up = toWorld(L.upper);
    const leg = { rotary: !!(L.rotary !== false && L.axis), pv, lo, up, rod: len(sub(up, lo)) };
    if (leg.rotary) {
      const ax = norm(toWorld(L.axis));
      const h = cross([0, 0, 1], ax);
      const e1 = len(h) > 1e-6 ? norm(h) : [1, 0, 0];
      let e2 = norm(cross(ax, e1));
      if (e2[2] < 0) e2 = scl(e2, -1);
      const t = sub(lo, pv), along = dot(t, ax), radial = sub(t, scl(ax, along));
      Object.assign(leg, { ax, e1, e2, off: along, arm: len(radial) });
      leg.theta0 = leg.theta = Math.atan2(dot(radial, e2), dot(radial, e1));
    } else {
      leg.base = lo;
      leg.mid = leg.rod;                               // leg length at neutral
    }
    return leg;
  }

  /* Crank angle that puts the rod end at a fixed distance from T. Picks the solution nearest the
     previous angle so the arm never flips. reach=false means no solution: the closest angle is used. */
  function solveCrank(leg, T) {
    const c0 = add(leg.pv, scl(leg.ax, leg.off));      // arm plane centre on the shaft
    const d = sub(T, c0);
    const A = dot(d, leg.e1), B = dot(d, leg.e2), Z = dot(d, leg.ax);
    const rho = Math.hypot(A, B);
    const K = (A * A + B * B + Z * Z + leg.arm * leg.arm - leg.rod * leg.rod) / (2 * leg.arm);
    const reach = rho > 1e-9 && Math.abs(K) <= rho;
    const base = Math.atan2(B, A), off = Math.acos(clamp(rho > 1e-9 ? K / rho : 1, -1, 1));
    const near = x => Math.abs(Math.atan2(Math.sin(x - leg.theta), Math.cos(x - leg.theta)));
    const a1 = base + off, a2 = base - off;
    const theta = near(a1) <= near(a2) ? a1 : a2;
    const foot = add(c0, add(scl(leg.e1, leg.arm * Math.cos(theta)), scl(leg.e2, leg.arm * Math.sin(theta))));
    return { theta, foot, reach, rodError: Math.abs(len(sub(T, foot)) - leg.rod) };
  }

  root.RigMath = { AXES, D2R, clamp, add, sub, scl, dot, cross, len, norm, lerp, toWorld, rotation, apply, transform,
    sfx4Device, sfx4Corners, sfx4Pose, knaufLanes, knaufPose, laneToUnit, FIRMWARE_RANGE, hexLegs, prepLeg, solveCrank };
})(typeof window !== "undefined" ? window : globalThis);
