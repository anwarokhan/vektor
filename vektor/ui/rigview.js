"use strict";
/* Vektor rig view: a true-scale 3D drawing of the rig, moving with the pose it is given.

   Display only. It draws the numbers it is handed (command after safety, disarmed preview, a local
   visual preview) and never sends anything. Physical units come from RigMath, which mirrors the
   drivers. One class serves the Drive page, the Rig page, the HUD and the stream view, each with its
   own camera.

   World space: x = driver's right, y = forward, z = up, millimetres. */
(function () {
  const M = window.RigMath;
  const D2R = Math.PI / 180;
  const MONO = "'Cascadia Mono', Consolas, ui-monospace, monospace";
  const VIEWS = { iso: [-138, 24], front: [180, 7], side: [90, 7], top: [0, 89.5], chase: [0, 14] };
  // "Real" draws the movement true to size; "Scaled" exaggerates it on screen only, more for the 4DOF,
  // whose few degrees are hard to see. The numbers, the actuator labels and the real rig are always true size.
  const SCALED = { sfx4: 3, knauf6: 2 };
  const scaledMag = kind => SCALED[kind] || 2;

  /* ---------------------------------------------------------------- colours from the theme */
  function hexRgb(s, fb) {
    s = (s || "").trim();
    let m = /^#([0-9a-f]{6})$/i.exec(s);
    if (m) return [parseInt(m[1].slice(0, 2), 16), parseInt(m[1].slice(2, 4), 16), parseInt(m[1].slice(4, 6), 16)];
    m = /^#([0-9a-f]{3})$/i.exec(s);
    if (m) return [...m[1]].map(c => parseInt(c + c, 16));
    m = /rgba?\(([^)]+)\)/.exec(s);
    if (m) return m[1].split(",").slice(0, 3).map(x => +x);
    return fb;
  }
  const rgb = (c, a = 1) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
  const shade = (c, k) => [Math.min(255, c[0] * k), Math.min(255, c[1] * k), Math.min(255, c[2] * k)];
  const mix = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];

  function palette(node) {
    const cs = getComputedStyle(node);
    const v = (name, fb) => hexRgb(cs.getPropertyValue(name), fb);
    return {
      acc: v("--acc", [34, 211, 238]), acc2: v("--acc2", [167, 139, 250]), text: v("--text", [230, 236, 247]),
      mut: v("--mut", [138, 150, 173]), dim: v("--dim", [110, 122, 145]), panel: v("--panel", [14, 21, 36]),
      bg: v("--bg", [7, 11, 20]), warn: v("--warn", [251, 191, 36]), ok: v("--ok", [52, 211, 153]),
      metal: v("--rig-metal", [58, 72, 98]), frame: v("--rig-frame", [38, 48, 68]), chrome: v("--rig-chrome", [205, 216, 232]),
      grid: v("--line2", [38, 50, 74]), seat: v("--rig-seat", [44, 50, 64]),
    };
  }

  /* ---------------------------------------------------------------- pose buffer: smooth, never extrapolate */
  class PoseBuffer {
    constructor() { this.q = []; this.key = null; }
    push(key, t, pose) {
      const last = this.q[this.q.length - 1];
      if (key !== this.key || (last && t < last.t)) { this.q = []; this.key = key; }
      if (last && Math.abs(t - last.t) < 1e-9) { last.pose = pose; return; }
      this.q.push({ t, at: performance.now() / 1000, pose });
      if (this.q.length > 8) this.q.shift();
    }
    sample() {
      const q = this.q;
      if (!q.length) return null;
      if (q.length === 1) return q[0].pose;
      const last = q[q.length - 1], gap = Math.min(0.12, last.t - q[q.length - 2].t);
      const tNow = last.t + (performance.now() / 1000 - last.at) - gap;     // one interval behind the newest sample
      if (tNow >= last.t) return last.pose;                                 // never run ahead of real data
      for (let i = q.length - 1; i > 0; i--) {
        const a = q[i - 1], b = q[i];
        if (tNow >= a.t) {
          const k = (tNow - a.t) / Math.max(1e-6, b.t - a.t), out = {};
          for (const ax of M.AXES) out[ax] = (a.pose[ax] || 0) + ((b.pose[ax] || 0) - (a.pose[ax] || 0)) * k;
          return out;
        }
      }
      return q[0].pose;
    }
  }

  /* ---------------------------------------------------------------- the view */
  class RigView {
    constructor(canvas, opts = {}) {
      this.c = canvas;
      this.o = Object.assign({ interactive: true, chrome: true, id: canvas.id || "rig" }, opts);
      this.cam = { az: VIEWS.iso[0], el: VIEWS.iso[1], zoom: 1, pan: [0, 0, 0], fov: 30 };
      this.mag = 1; this.motion = "real"; this.labels = true; this.cockpit = true; this.showG = true; this.gTrail = [];
      this._fitKey = ""; this._fitS = 1; this.fitPts = [];
      this.buf = new PoseBuffer();
      this.frame = { mode: "idle", label: "", pose: {} };
      this.pal = palette(canvas);
      this.dirty = true;
      this.restore();
      if (this.o.tiny) { this.labels = false; this.cam.zoom = this.o.zoom || 1.15; }      // thumbnails: no text, a little closer
      if (this.o.chrome) this.buildChrome();
      if (this.o.interactive) this.bindInput();
    }

    /* ---- persistence of camera and toggles (per view, this browser only) */
    restore() {
      try {
        const s = JSON.parse(localStorage.getItem("vk.view." + this.o.id) || "null");
        if (s && typeof s === "object") {
          if (Number.isFinite(s.az)) this.cam.az = s.az;
          if (Number.isFinite(s.el)) this.cam.el = M.clamp(s.el, -5, 89.5);
          if (Number.isFinite(s.zoom)) this.cam.zoom = M.clamp(s.zoom, 0.35, 4);
          if (s.motion === "real" || s.motion === "scaled") { this.motion = s.motion; this.magChosen = true; }
          if (typeof s.labels === "boolean") this.labels = s.labels;
          if (typeof s.cockpit === "boolean") this.cockpit = s.cockpit;
          if (typeof s.g === "boolean") this.showG = s.g;
        }
      } catch (_) { /* storage can be unavailable; defaults are fine */ }
    }
    save() {
      try {
        localStorage.setItem("vk.view." + this.o.id, JSON.stringify({ az: this.cam.az, el: this.cam.el, zoom: this.cam.zoom,
          motion: this.magChosen ? this.motion : undefined, labels: this.labels, cockpit: this.cockpit, g: this.showG }));
      } catch (_) { /* ignore */ }
    }

    /* ---- HTML around the canvas: status badge, readout and a compact toolbar */
    buildChrome() {
      const box = this.c.parentElement;
      const mk = (tag, cls, html) => { const e = document.createElement(tag); e.className = cls; if (html != null) e.innerHTML = html; box.appendChild(e); return e; };
      this.ui = { badge: mk("div", "vz-badge"), read: mk("div", "vz-read"), warn: mk("div", "vz-warn hidden"), tools: mk("div", "vz-tools") };
      this.ui.badge.setAttribute("role", "status");
      const tools = [
        ["iso", "Iso view (1)", '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z M12 12l8-4.5 M12 12v9 M12 12L4 7.5"/>'],
        ["front", "Front view (2)", '<rect x="5" y="6" width="14" height="12" rx="1.5"/><path d="M5 14h14"/>'],
        ["side", "Side view (3)", '<path d="M3 15h18M6 15l3-7h7l3 7M8 18v-3M17 18v-3"/>'],
        ["top", "Top view (4)", '<rect x="6" y="3" width="12" height="18" rx="2"/><path d="M12 6v4"/>'],
        ["fit", "Fit to view (0 or double-click)", '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>'],
        ["labels", "Labels (L)", '<path d="M4 7h10l5 5-5 5H4z"/>'],
        ["cockpit", "Cockpit or mechanism only (C)", '<path d="M7 20v-7c0-2 1-3 3-3h5M7 13h8l2-6"/><circle cx="17" cy="5" r="1.5"/>'],
        ["g", "Live g-forces from the game (G)", '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/><circle cx="15" cy="9" r="1.6" class="fill"/>'],
        ["max", "Enlarge (F)", '<path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/>'],
      ];
      // Real / Scaled movement switch (M toggles it)
      const seg = document.createElement("div");
      seg.className = "vz-seg"; seg.setAttribute("role", "group"); seg.setAttribute("aria-label", "How movement is drawn");
      for (const [m, label, tip] of [["real", "Real", "Real movement: exactly as far as the rig will move (M)"],
                                       ["scaled", "Scaled", "Scaled movement: exaggerated on screen so it's easy to see; the numbers stay true (M)"]]) {
        const b = document.createElement("button");
        b.type = "button"; b.dataset.m = m; b.title = tip; b.textContent = label;
        b.addEventListener("click", () => this.setMotion(m));
        seg.appendChild(b);
      }
      this.ui.tools.appendChild(seg);
      this.ui.seg = seg;
      for (const [k, tip, path] of tools) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "vz-tool"; b.dataset.k = k; b.title = tip; b.setAttribute("aria-label", tip);
        b.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`;
        b.addEventListener("click", () => this.command(k));
        this.ui.tools.appendChild(b);
      }
      this.syncTools();
    }
    syncTools() {
      if (!this.ui) return;
      if (this.ui.seg) for (const b of this.ui.seg.children) {
        const on = b.dataset.m === this.motion;
        b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on));
        if (b.dataset.m === "scaled") b.textContent = "Scaled ×" + scaledMag(this.kind);
      }
      for (const b of this.ui.tools.children) {
        const k = b.dataset.k;
        if (!k) continue;
        b.classList.toggle("on", (k === "labels" && this.labels) || (k === "cockpit" && this.cockpit) || (k === "g" && this.showG)
          || (k === "max" && this.maxed()) || (VIEWS[k] && this.viewName() === k));
      }
    }
    viewName() {
      for (const [k, [az, el]] of Object.entries(VIEWS)) if (Math.abs(this.cam.az - az) < 0.5 && Math.abs(this.cam.el - el) < 0.5) return k;
      return "";
    }
    maxed() { const p = this.c.closest(".vz-host"); return !!(p && p.classList.contains("vz-max")); }
    setMotion(m) {
      this.motion = m === "scaled" ? "scaled" : "real";
      this.magChosen = true;
      this.mag = this.motion === "scaled" ? scaledMag(this.kind) : 1;
      this.dirty = true;
      this.syncTools(); this.save();
      if (this.o && typeof this.o.onChange === "function") this.o.onChange();
    }
    command(k) {
      if (VIEWS[k]) { [this.cam.az, this.cam.el] = VIEWS[k]; this.cam.pan = [0, 0, 0]; }
      else if (k === "fit") { this.cam.zoom = 1; this.cam.pan = [0, 0, 0]; }
      else if (k === "mag") { this.setMotion(this.motion === "real" ? "scaled" : "real"); return; }
      else if (k === "labels") this.labels = !this.labels;
      else if (k === "cockpit") this.cockpit = !this.cockpit;
      else if (k === "g") this.showG = !this.showG;
      else if (k === "max") {
        const p = this.c.closest(".vz-host");
        if (p) { p.classList.toggle("vz-max"); document.body.classList.toggle("vz-maxed", p.classList.contains("vz-max")); }
      }
      this.save(); this.syncTools(); this.dirty = true;
    }

    bindInput() {
      const c = this.c;
      c.tabIndex = 0;
      c.setAttribute("role", "img");
      let drag = null;
      c.addEventListener("pointerdown", e => {
        c.setPointerCapture(e.pointerId); drag = { x: e.clientX, y: e.clientY, pan: e.shiftKey || e.button === 1 };
      });
      c.addEventListener("pointermove", e => {
        if (!drag) return;
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        drag.x = e.clientX; drag.y = e.clientY;
        if (drag.pan) this.panBy(dx, dy);
        else { this.cam.az -= dx * 0.4; this.cam.el = M.clamp(this.cam.el + dy * 0.3, -5, 89.5); }
        this.dirty = true; this.syncTools();
      });
      const end = () => { if (drag) { drag = null; this.save(); } };
      c.addEventListener("pointerup", end); c.addEventListener("pointercancel", end);
      c.addEventListener("dblclick", () => this.command("fit"));
      c.addEventListener("wheel", e => {         // zoom only while the pointer is over the view
        e.preventDefault();
        this.cam.zoom = M.clamp(this.cam.zoom * Math.exp(-e.deltaY * 0.0012), 0.35, 4);
        this.dirty = true; clearTimeout(this._wt); this._wt = setTimeout(() => this.save(), 300);
      }, { passive: false });
      c.addEventListener("keydown", e => {
        if (e.key === "Escape") return;          // Escape belongs to STOP
        const k = { ArrowLeft: () => { this.cam.az += 10; }, ArrowRight: () => { this.cam.az -= 10; },
          ArrowUp: () => { this.cam.el = M.clamp(this.cam.el + 5, -5, 89.5); }, ArrowDown: () => { this.cam.el = M.clamp(this.cam.el - 5, -5, 89.5); },
          "+": () => { this.cam.zoom = M.clamp(this.cam.zoom * 1.15, 0.35, 4); }, "=": () => { this.cam.zoom = M.clamp(this.cam.zoom * 1.15, 0.35, 4); },
          "-": () => { this.cam.zoom = M.clamp(this.cam.zoom / 1.15, 0.35, 4); },
          0: () => this.command("fit"), 1: () => this.command("iso"), 2: () => this.command("front"), 3: () => this.command("side"),
          4: () => this.command("top"), m: () => this.command("mag"), l: () => this.command("labels"), c: () => this.command("cockpit"), g: () => this.command("g"),
          f: () => this.command("max") }[e.key.length === 1 ? e.key.toLowerCase() : e.key];
        if (!k) return;
        e.preventDefault(); k(); this.dirty = true; this.save(); this.syncTools();
      });
    }
    panBy(dx, dy) {
      const s = this.scale || 1, r = this.basis;
      if (!r) return;
      const k = 1 / s;
      this.cam.pan = M.add(this.cam.pan, M.add(M.scl(r.right, -dx * k), M.scl(r.up, dy * k)));
      const lim = this.radius || 1000;                  // keep the rig recoverable
      const l = M.len(this.cam.pan);
      if (l > lim) this.cam.pan = M.scl(this.cam.pan, lim / l);
    }

    /* ---- the rig model */
    setRig(cfg) {
      const key = JSON.stringify(cfg);
      if (key === this.rigKey) return;
      this.rigKey = key;
      this.kind = cfg.kind;
      // A 4DOF moves a few degrees at most, which is hard to see at true scale, so until you pick a
      // magnification it is drawn ×3 (on screen only, with a chip saying so). 6DOF rigs start at true scale.
      if (!this.magChosen) this.motion = cfg.kind === "sfx4" ? "scaled" : "real";
      this.mag = this.motion === "scaled" ? scaledMag(cfg.kind) : 1;
      this.syncTools();
      if (cfg.kind === "sfx4") this.buildSfx4(cfg);
      else this.buildHex(cfg);
      this.fitStatic();
      this.dirty = true;
    }

    buildSfx4(cfg) {
      const L = cfg.layout, c = cfg.config;
      const pts = ["fl", "fr", "rl", "rr"].map(k => [-L.positions[k][0], L.positions[k][1]]);
      const cx = pts.reduce((s, p) => s + p[0], 0) / 4, cy = pts.reduce((s, p) => s + p[1], 0) / 4;
      const hf = L.mount_height || 280;
      const feet = pts.map(p => [p[0] - cx, p[1] - cy, 0]);
      const front = Math.max(...feet.map(p => p[1])), rear = Math.min(...feet.map(p => p[1]));
      // the side rails run just inside the actuators (each actuator bolts to a rail's outer face through a plate)
      // and a cross member joins the rails at each actuator row
      const lx = feet.filter(p => p[0] < 0).map(p => p[0]), rx = feet.filter(p => p[0] >= 0).map(p => p[0]);
      let x0 = (lx.length ? Math.max(...lx) : -306) + 56, x1 = (rx.length ? Math.min(...rx) : 306) - 56;
      if (x1 - x0 < 300) { const m = (x0 + x1) / 2; x0 = m - 150; x1 = m + 150; }
      const rows = [(feet[0][1] + feet[1][1]) / 2, (feet[2][1] + feet[3][1]) / 2];
      // the frame's length and where it sits along the actuators: from the upper-rig settings when given
      const ck = L.cockpit;
      let y0 = rear - 140, y1 = front + 330;
      if (ck && ck.length > 0) {
        const c = Number(ck.forward) || 0;
        y0 = Math.min(c - ck.length / 2, rear - 60); y1 = Math.max(c + ck.length / 2, front + 60);
      }
      const frame = { x0, x1, y0, y1, z: hf, rows };
      this.com = ck && ck.com_forward != null && ck.com_side != null
        ? [-((Number(ck.side) || 0) + ck.com_side), (Number(ck.forward) || 0) + ck.com_forward, hf + (ck.com_height != null ? ck.com_height : 300)] : null;
      this.sfx = { cfg: c, spacing: cfg.spacing, feet, hf, casing: L.casing_length || 430, motorTop: L.motor_on_top !== false,
        frame, warning: cfg.spacing && cfg.spacing.warning };
      this.pivot = [0, 0, hf];
      this.cockpitBox = frame;
    }

    buildHex(cfg) {
      const lay = cfg.layout || {};
      let legs, outline = null;
      if (lay.preset === "custom") legs = M.hexLegs(lay.params);
      else if (lay.preset === "imported" && Array.isArray(lay.legs) && lay.legs.length >= 6) legs = lay.legs;
      else { legs = cfg.cad.legs; outline = cfg.cad.top_outline; }
      this.legs = legs.map(L => M.prepLeg({ ...L, rotary: L.rotary !== false && !!L.axis }));
      this.legsOk = legs.every(L => L.reach !== false);
      const tops = this.legs.map(L => L.up);
      this.pivot = tops.reduce((s, p) => M.add(s, M.scl(p, 1 / tops.length)), [0, 0, 0]);
      const order = idx => idx.sort((a, b) => Math.atan2(tops[a][0] - this.pivot[0], tops[a][1] - this.pivot[1]) - Math.atan2(tops[b][0] - this.pivot[0], tops[b][1] - this.pivot[1]));
      this.topRing = order(tops.map((_, i) => i));
      this.outline = outline ? outline.map(([X, Z]) => [-X, Z, this.pivot[2] + 8]) : null;
      const ck = Object.assign({ length: 1360, width: 605, forward: 290, side: 0 }, lay.cockpit || {});
      const ccx = -ck.side, ccy = ck.forward;
      const hz = (cfg.cad && cfg.cad.mount_top && (lay.preset || "cad") === "cad") ? cfg.cad.mount_top
        : ck.height > this.pivot[2] ? ck.height : this.pivot[2] + 46;
      this.com = ck.com_forward != null && ck.com_side != null
        ? [ccx - ck.com_side, ccy + ck.com_forward, hz + (ck.com_height != null ? ck.com_height : 300)] : null;
      const box = { x0: ccx - ck.width / 2, x1: ccx + ck.width / 2, y0: ccy - ck.length / 2, y1: ccy + ck.length / 2, z: hz };
      // cross members over the middle of each pair of top joints; posts carry the frame down to the platform
      const ring = this.topRing.map(i => tops[i]), mids = [];
      const gap = i => M.len(M.sub(ring[i], ring[(i + 1) % ring.length]));
      const start = gap(0) < gap(1) ? 0 : 1;
      for (let i = start; i < ring.length; i += 2) mids.push(M.scl(M.add(ring[i], ring[(i + 1) % ring.length]), 0.5));
      const rows = [];
      for (const m of mids.map(q => Math.max(box.y0 + 80, Math.min(box.y1 - 80, q[1]))).sort((a, b) => a - b))
        if (!rows.length || m - rows[rows.length - 1] > 80) rows.push(m);
      box.rows = rows;
      this.cockpitBox = box;
      this.posts = hz - this.pivot[2] > 12 ? rows.flatMap(y => [[box.x0 + 20, y], [box.x1 - 20, y]]) : [];
      this.knauf = cfg.knauf;
    }

    fitStatic() {
      const pts = [], b = this.cockpitBox, tall = b.z + 80 + (this.cockpit ? 720 : 40);
      if (this.kind === "sfx4") {
        const s = this.sfx;
        for (const x of [b.x0, b.x1]) for (const y of [b.y0, b.y1]) for (const z of [0, Math.max(tall, 30 + s.cfg.center + s.casing + 160)]) pts.push([x, y, z]);
        for (const f of s.feet) pts.push([f[0] - 50, f[1] - 50, 0], [f[0] + 50, f[1] + 50, 0]);
      } else {
        for (const L of this.legs) pts.push(L.pv, L.up, [L.pv[0], L.pv[1], 0]);
        for (const x of [b.x0, b.x1]) for (const y of [b.y0, b.y1]) pts.push([x, y, b.z], [x, y, tall]);
      }
      this.fitPts = pts.slice();
      const lo = [1e9, 1e9, 1e9], hi = [-1e9, -1e9, -1e9];
      for (const p of pts) for (let i = 0; i < 3; i++) { lo[i] = Math.min(lo[i], p[i]); hi[i] = Math.max(hi[i], p[i]); }
      this.center = M.scl(M.add(lo, hi), 0.5);
      this.radius = Math.max(150, M.len(M.sub(hi, lo)) / 2 * 0.9);
    }

    /* ---- what to draw */
    setFrame(f) {
      this.frame = f;
      if (f.pose) this.buf.push(f.key || f.mode, f.t || 0, f.pose);
      const sig = [f.mode, f.label, f.sub, f.tone, f.warn, f.highlight].join("|");
      if (f.highlight !== this._hl) { this._hl = f.highlight; this.dirty = true; }
      if (sig !== this.sig) { this.sig = sig; this.dirty = true; this.paintChrome(); }
    }
    paintChrome() {
      if (!this.ui) return;
      const f = this.frame;
      this.ui.badge.textContent = f.label || "";
      this.ui.badge.className = "vz-badge t-" + (f.tone || "idle");
      this.ui.warn.textContent = f.warn || "";
      this.ui.warn.classList.toggle("hidden", !f.warn);
    }
    themeChanged() { this.pal = palette(this.c); this.dirty = true; }

    physical(pose) {
      if (this.kind === "sfx4") {
        const r = M.sfx4Pose(pose, this.sfx.cfg, this.sfx.spacing);
        return r ? { phys: r.phys, act: r.actuators, scale: r.scale, device: r.device } : { phys: { surge: 0, sway: 0, heave: 0, pitch: 0, roll: 0, yaw: 0 } };
      }
      const k = this.knauf || { order: M.AXES, use: { surge: 6, sway: 6, heave: 5, pitch: 12, roll: 12, yaw: 10 }, invert: {} };
      const r = M.knaufPose(pose, k);
      return { phys: r.phys, lanes: r.lanes, device: r.device };
    }

    /* ---- render */
    draw() {
      const c = this.c, r = c.getBoundingClientRect();
      if (!r.width || !r.height || c.offsetParent === null || !(this.sfx || this.legs)) return false;
      const d = Math.min(2, window.devicePixelRatio || 1), W = Math.round(r.width * d), H = Math.round(r.height * d);
      if (c.width !== W || c.height !== H) { c.width = W; c.height = H; this.dirty = true; }
      const pose = this.buf.sample() || this.frame.pose || {};
      this.shownPose = pose;
      const gf = this.gBand() ? this.frame.g || null : null;
      const pkey = M.AXES.map(a => (pose[a] || 0).toFixed(5)).join(",") + (gf ? `|${gf.lon.toFixed(3)},${gf.lat.toFixed(3)}` : "");
      if (!this.dirty && pkey === this.lastPose) return false;
      this.lastPose = pkey; this.dirty = false;
      const t0 = performance.now();
      const g = c.getContext("2d");
      g.setTransform(d, 0, 0, d, 0, 0);
      g.clearRect(0, 0, r.width, r.height);
      this.w = r.width; this.h = r.height;
      this.setupCamera();
      const P = this.physical(pose);
      const shown = Object.assign({}, P.phys);
      for (const a of M.AXES) shown[a] = (P.phys[a] || 0) * this.mag;         // magnification is display only
      this.items = []; this.texts = [];
      this.drawFloor(g);
      if (this.kind === "sfx4") this.sceneSfx4(P, shown); else this.sceneHex(P, shown);
      if (this.frame.highlight) this.axisHint(this.frame.highlight, shown);
      this.items.sort((a, b) => b.z - a.z);
      for (const it of this.items) it.f(g);
      this.drawTexts(g);
      this.drawTriad(g);
      if (this.gBand()) this.drawG(g, gf);
      if (!gf) this.gTrail = [];
      this.readout(P);
      this.drawMs = performance.now() - t0;
      return true;
    }

    /* The part of the canvas the rig may use: the status badge, the toolbar, the readout and the g-force
       ring each keep their own strip, so nothing is ever drawn over the model. */
    gR() { return Math.max(16, Math.min(36, Math.min(this.w, this.h) * 0.07)); }
    gBand() { return this.showG && (this.ui || this.o.gBand) ? 2 * this.gR() + 24 : 0; }
    safeArea() {
      const w = this.w, h = this.h, g = this.gBand();
      if (this.ui) {                                   // badge (left) and toolbar (right) share the top strip
        const key = `${w}|${this.ui.warn.classList.contains("hidden")}|${this.ui.badge.textContent}`;
        if (key !== this._topKey) {
          this._topKey = key;
          const bottom = el => (el && !el.classList.contains("hidden") ? el.offsetTop + el.offsetHeight : 0);
          // a long status badge pushes the toolbar down rather than running under it
          const t = this.ui.tools;
          t.style.top = "";
          if (this.ui.badge.offsetLeft + this.ui.badge.offsetWidth + 8 > t.offsetLeft) t.style.top = bottom(this.ui.badge) + 6 + "px";
          this.topH = Math.max(40, bottom(this.ui.badge), bottom(this.ui.tools), bottom(this.ui.warn));
        }
        return { l: 12, t: this.topH + 8, r: w - 12, b: h - Math.max(this.readH || 0, g, 34) - 6 };
      }
      const m = this.o.tiny ? 3 : 8;
      return { l: m, t: m, r: w - m, b: h - m - g };
    }
    view(az, el, dist, center) {
      const dir = [Math.cos(el) * Math.sin(az), -Math.cos(el) * Math.cos(az), Math.sin(el)], fwd = M.scl(dir, -1);
      let right = M.cross(fwd, [0, 0, 1]);
      if (M.len(right) < 1e-6) right = [Math.cos(az), Math.sin(az), 0];
      right = M.norm(right);
      return { eye: M.add(center, M.scl(dir, dist)), fwd, right, up: M.cross(right, fwd) };
    }
    bounds(v) {          // projected extent of the neutral model before scaling: [minx, maxx, miny, maxy]
      let a = Infinity, b = -Infinity, c = Infinity, d = -Infinity;
      for (const p of this.fitPts) {
        const q = M.sub(p, v.eye), z = Math.max(1, M.dot(q, v.fwd)), x = M.dot(q, v.right) / z, y = -M.dot(q, v.up) / z;
        if (x < a) a = x; if (x > b) b = x; if (y < c) c = y; if (y > d) d = y;
      }
      return [a, b, c, d];
    }
    setupCamera() {
      const az = this.cam.az * D2R, el = this.cam.el * D2R;
      const dist = this.radius / Math.sin(this.cam.fov * D2R / 2) * 1.08;      // sets the perspective, not the size
      const v0 = this.view(az, el, dist, this.center);
      this.basis = Object.assign({}, v0, { eye: M.add(v0.eye, this.cam.pan) });
      const safe = this.safe = this.safeArea(), sw = Math.max(40, safe.r - safe.l), sh = Math.max(40, safe.b - safe.t);
      const key = [Math.round(this.cam.el * 2), sw, sh, this.rigKey, this.cockpit].join("|");
      if (key !== this._fitKey) {        // one size for every heading at this elevation: orbiting never resizes the rig
        this._fitKey = key;
        let s = Infinity;
        for (let i = 0; i < 16; i++) {
          const b = this.bounds(this.view(i / 16 * 2 * Math.PI, el, dist, this.center));
          s = Math.min(s, sw / Math.max(1e-6, b[1] - b[0]), sh / Math.max(1e-6, b[3] - b[2]));
        }
        this._fitS = s * 0.93;
      }
      const b = this.bounds(v0), s = this._fitS, z = this.cam.zoom, Cx = (safe.l + safe.r) / 2, Cy = (safe.t + safe.b) / 2;
      this.focal = s * z;
      this.cx = Cx + z * (Cx - s * (b[0] + b[1]) / 2 - Cx);
      this.cy = Cy + z * (Cy - s * (b[2] + b[3]) / 2 - Cy);
      this.scale = this.focal / dist;
    }
    proj(p) {
      const b = this.basis, v = M.sub(p, b.eye), z = Math.max(1, M.dot(v, b.fwd));
      return [this.cx + M.dot(v, b.right) / z * this.focal, this.cy - M.dot(v, b.up) / z * this.focal, z];
    }
    px(mm, z) { return Math.max(0.6, mm * this.focal / z); }

    /* ---- primitives (depth sorted) */
    push(z, f) { this.items.push({ z, f }); }
    tube(a, b, rad, col, opts = {}) {
      const A = this.proj(a), B = this.proj(b), z = (A[2] + B[2]) / 2, w = this.px(rad * 2, z);
      this.push(z - (opts.bias || 0), g => {
        g.lineCap = opts.square ? "butt" : "round";
        g.strokeStyle = rgb(shade(col, 0.62), opts.alpha || 1); g.lineWidth = w;
        g.beginPath(); g.moveTo(A[0], A[1]); g.lineTo(B[0], B[1]); g.stroke();
        g.strokeStyle = rgb(col, opts.alpha || 1); g.lineWidth = w * 0.62;
        g.beginPath(); g.moveTo(A[0], A[1]); g.lineTo(B[0], B[1]); g.stroke();
        if (w > 3) {
          const dx = B[0] - A[0], dy = B[1] - A[1], l = Math.hypot(dx, dy) || 1, ox = -dy / l * w * 0.18, oy = dx / l * w * 0.18;
          g.strokeStyle = rgb(mix(col, [255, 255, 255], 0.55), 0.55 * (opts.alpha || 1)); g.lineWidth = Math.max(0.6, w * 0.14);
          g.beginPath(); g.moveTo(A[0] - ox, A[1] - oy); g.lineTo(B[0] - ox, B[1] - oy); g.stroke();
        }
      });
    }
    ball(p, rad, col) {
      const A = this.proj(p), R = this.px(rad, A[2]);
      this.push(A[2] - rad, g => {
        const gr = g.createRadialGradient(A[0] - R * 0.35, A[1] - R * 0.35, R * 0.1, A[0], A[1], R);
        gr.addColorStop(0, rgb(mix(col, [255, 255, 255], 0.6))); gr.addColorStop(1, rgb(shade(col, 0.45)));
        g.fillStyle = gr; g.beginPath(); g.arc(A[0], A[1], R, 0, 7); g.fill();
      });
    }
    face(pts, col, opts = {}) {
      const Q = pts.map(p => this.proj(p));
      const n = M.norm(M.cross(M.sub(pts[1], pts[0]), M.sub(pts[2], pts[0])));
      const view = M.norm(M.sub(this.basis.eye, pts[0]));
      if (opts.cull && M.dot(n, view) < 0) return;
      const light = M.norm([-0.35, -0.55, 0.9]);
      const k = 0.5 + 0.55 * Math.abs(M.dot(n, light));
      const z = Q.reduce((s, q) => s + q[2], 0) / Q.length;
      this.push(z - (opts.bias || 0), g => {
        g.beginPath(); Q.forEach((q, i) => (i ? g.lineTo(q[0], q[1]) : g.moveTo(q[0], q[1]))); g.closePath();
        if (col) { g.fillStyle = rgb(shade(col, k), opts.alpha == null ? 1 : opts.alpha); g.fill(); }
        if (opts.edge) { g.strokeStyle = opts.edge; g.lineWidth = opts.lw || 1; g.stroke(); }
      });
    }
    box(c, ax, half, col, opts = {}) {      // ax: three unit vectors; half: half sizes along them
      const corner = (i, j, k) => M.add(c, M.add(M.scl(ax[0], half[0] * i), M.add(M.scl(ax[1], half[1] * j), M.scl(ax[2], half[2] * k))));
      const F = [[[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1]], [[-1, -1, 1], [-1, 1, 1], [1, 1, 1], [1, -1, 1]],
        [[-1, -1, -1], [-1, -1, 1], [1, -1, 1], [1, -1, -1]], [[-1, 1, -1], [1, 1, -1], [1, 1, 1], [-1, 1, 1]],
        [[-1, -1, -1], [-1, 1, -1], [-1, 1, 1], [-1, -1, 1]], [[1, -1, -1], [1, -1, 1], [1, 1, 1], [1, 1, -1]]];
      const edge = rgb(mix(col, [255, 255, 255], 0.3), opts.edgeA == null ? 0.4 : opts.edgeA);
      const flip = M.dot(M.cross(ax[0], ax[1]), ax[2]) > 0;        // the face lists are wound for left-handed axes
      for (const f of F) this.face((flip ? f.slice().reverse() : f).map(v => corner(...v)), col, { cull: true, edge, lw: 0.7, bias: opts.bias, alpha: opts.alpha });
    }
    /* a solid swept across x (xa..xb) from a side outline given as [y, z] points (moving frame) */
    prismX(X, prof, xa, xb, col, opts = {}) {
      let area = 0;
      for (let i = 0; i < prof.length; i++) { const a = prof[i], b = prof[(i + 1) % prof.length]; area += a[0] * b[1] - b[0] * a[1]; }
      const P = area < 0 ? prof.slice().reverse() : prof;           // counter-clockwise in (y, z): +x is outward
      const A = P.map(([y, z]) => X.at([xa, y, z])), B = P.map(([y, z]) => X.at([xb, y, z]));
      const o = { cull: true, edge: rgb(mix(col, [255, 255, 255], 0.3), opts.edgeA == null ? 0.3 : opts.edgeA), lw: 0.7, bias: opts.bias, alpha: opts.alpha };
      this.face(B, col, o);
      this.face(A.slice().reverse(), col, o);
      for (let i = 0; i < P.length; i++) { const j = (i + 1) % P.length; this.face([A[i], A[j], B[j], B[i]], col, o); }
    }
    boxX(X, c, ax, half, col, opts) { this.box(X.at(c), ax.map(a => X.dir(a)), half, col, opts); }
    /* a straight length of aluminium profile from a to b (moving frame), w wide and h tall */
    beamX(X, a, b, w, h, col, opts = {}) {
      const A = X.at(a), B = X.at(b), ax = M.norm(M.sub(B, A));
      let up = X.dir([0, 0, 1]);
      if (Math.abs(M.dot(ax, up)) > 0.95) up = X.dir([0, 1, 0]);
      const side = M.norm(M.cross(ax, up));
      this.box(M.scl(M.add(A, B), 0.5), [ax, side, M.cross(side, ax)], [M.len(M.sub(B, A)) / 2, w / 2, h / 2], col, opts);
    }
    /* a smooth ring (wheel rim): one path, shaded, with an optional accent arc at the top */
    torus(c, n, R, r, col, accent) {
      n = M.norm(n);
      const ref = Math.abs(n[2]) < 0.9 ? [0, 0, 1] : [0, 1, 0];
      const v = M.norm(M.sub(ref, M.scl(n, M.dot(ref, n)))), u = M.cross(v, n);       // v: up in the ring's plane
      const N = 56, P = [];
      for (let i = 0; i <= N; i++) { const a = i / N * 2 * Math.PI; P.push(this.proj(M.add(c, M.add(M.scl(u, R * Math.cos(a)), M.scl(v, R * Math.sin(a)))))); }
      const zc = P.reduce((s, q) => s + q[2], 0) / P.length, w = this.px(2 * r, zc);
      const path = (g, from = 0, to = N) => { g.beginPath(); for (let i = from; i <= to; i++) (i === from ? g.moveTo : g.lineTo).call(g, P[i][0], P[i][1]); };
      this.push(zc, g => {
        g.lineJoin = "round"; g.lineCap = "round";
        g.strokeStyle = rgb(shade(col, 0.5)); g.lineWidth = w; path(g); g.stroke();
        g.strokeStyle = rgb(col); g.lineWidth = w * 0.62; path(g); g.stroke();
        g.strokeStyle = rgb(mix(col, [255, 255, 255], 0.5), 0.45); g.lineWidth = Math.max(0.6, w * 0.16); path(g, Math.round(N * 0.05), Math.round(N * 0.45)); g.stroke();
        if (accent) { g.strokeStyle = rgb(accent); g.lineWidth = w * 0.7; path(g, Math.round(N * 0.23), Math.round(N * 0.27)); g.stroke(); }
      });
    }
    line(a, b, col, w = 1, dash) {
      const A = this.proj(a), B = this.proj(b);
      this.push((A[2] + B[2]) / 2, g => {
        g.setLineDash(dash || []); g.strokeStyle = col; g.lineWidth = w; g.lineCap = "round";
        g.beginPath(); g.moveTo(A[0], A[1]); g.lineTo(B[0], B[1]); g.stroke(); g.setLineDash([]);
      });
    }
    ring(c, n, rad, thick, col) {
      n = M.norm(n);
      const u = M.norm(M.len(M.cross(n, [0, 0, 1])) > 1e-6 ? M.cross(n, [0, 0, 1]) : [1, 0, 0]), v = M.cross(n, u);
      const N = 28, pts = [];
      for (let i = 0; i <= N; i++) { const a = i / N * 2 * Math.PI; pts.push(M.add(c, M.add(M.scl(u, rad * Math.cos(a)), M.scl(v, rad * Math.sin(a))))); }
      for (let i = 0; i < N; i++) this.tube(pts[i], pts[i + 1], thick, col);
    }
    text(p, s, col, opts = {}) { const A = this.proj(p); this.texts.push({ A, s, col, ...opts }); }

    drawFloor(g) {
      const pal = this.pal, R = this.radius * 1.15, step = R > 900 ? 250 : R > 300 ? 100 : 25;
      g.lineWidth = 1;
      const n = Math.ceil(R / step);
      for (let i = -n; i <= n; i++) {
        const a = (i % (step === 250 ? 2 : 5) === 0) ? 0.16 : 0.07;
        g.strokeStyle = rgb(pal.grid, a);
        const p1 = this.proj([i * step + this.center[0], -R + this.center[1], 0]), p2 = this.proj([i * step + this.center[0], R + this.center[1], 0]);
        const p3 = this.proj([-R + this.center[0], i * step + this.center[1], 0]), p4 = this.proj([R + this.center[0], i * step + this.center[1], 0]);
        g.beginPath(); g.moveTo(p1[0], p1[1]); g.lineTo(p2[0], p2[1]); g.moveTo(p3[0], p3[1]); g.lineTo(p4[0], p4[1]); g.stroke();
      }
      // a soft contact shadow under the rig
      const C = this.proj([this.center[0], this.center[1], 0]), rx = this.px(this.radius * 0.8, C[2]);
      const gr = g.createRadialGradient(C[0], C[1], 0, C[0], C[1], rx);
      gr.addColorStop(0, "rgba(0,0,0,0.34)"); gr.addColorStop(1, "rgba(0,0,0,0)");
      g.save(); g.translate(C[0], C[1]); g.scale(1, Math.max(0.25, Math.sin(this.cam.el * D2R)) * 0.9); g.translate(-C[0], -C[1]);
      g.fillStyle = gr; g.beginPath(); g.arc(C[0], C[1], rx, 0, 7); g.fill(); g.restore();
    }

    /* The cockpit on the moving frame, at true scale for the frame size: 80x40 aluminium profile (two side rails,
       cross members at the ends, at every mount row and under the seat and pedals), a bucket seat on sliders, a
       wheel deck with a direct-drive base on a wedge and a round wheel, and an inclined pedal deck. Generic, not your seat. */
    cockpitParts(X, box, pal, alpha = 1) {
      const { x0, x1, y0, y1, z } = box, L = y1 - y0, W = x1 - x0, cx = (x0 + x1) / 2;
      const P = 40, H = 80, zc = z + H / 2, top = z + H, xl = x0 + P / 2, xr = x1 - P / 2;
      const frame = pal.frame, metal = pal.metal, k = Math.max(0.75, Math.min(1, L / 1400));
      const I = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1], o = { alpha };
      const rail = (a, b, w = P, h = H, col = frame) => this.beamX(X, a, b, w, h, col, o);
      const D = 470 * k, sy = y0 + L * 0.27, wy = y0 + L * 0.665;           // seat pan depth and centre, wheel deck
      const pr = 40 * D2R, Lp = 300 * k, pyF = y1 - P / 2, pyB = pyF - Lp * Math.cos(pr) - P / 2;   // pedal plate
      rail([xl, y0, zc], [xl, y1, zc]);
      rail([xr, y0, zc], [xr, y1, zc]);
      const want = [y0 + P / 2, y1 - P / 2, ...(box.rows || []), sy - D * 0.3, sy + D * 0.3, pyB].sort((p, q) => p - q), cross = [];
      for (const y of want) if (!cross.length || y - cross[cross.length - 1] > P * 1.6) cross.push(y);
      for (const y of cross) rail([xl + P / 2, y, zc], [xr - P / 2, y, zc]);
      const fa = X.at([cx, y1 + 50, z + 6]), fb = X.at([cx, y1 + 210, z + 6]);       // FRONT marker ahead of the frame
      this.tube(fa, fb, 9, pal.ok, { bias: -1 });
      for (const sg of [-1, 1]) this.tube(fb, X.at([cx + sg * 40, y1 + 160, z + 6]), 9, pal.ok, { bias: -1 });
      this.text(fb, "FRONT", pal.ok, { dx: 10, small: true });
      if (!this.cockpit) return;

      // seat on two sliders that sit on the seat cross members
      const seatW = Math.min(540, Math.max(420, W * 0.92));
      for (const sg of [-1, 1]) rail([cx + sg * seatW * 0.28, sy - D / 2 + 40, top + 10], [cx + sg * seatW * 0.28, sy + D / 2 - 40, top + 10], 26, 20, shade(metal, 1.1));
      this.seatX(X, cx, sy, top + 20, seatW, D, pal, alpha);

      // wheel deck: uprights on the side rails, a crossbar, a plate, a wedge, the direct-drive base and the wheel
      const deck = top + 290 * k + 40, plateTop = deck + P / 2 + 12;
      for (const x of [xl, xr]) rail([x, wy, top], [x, wy, deck + P / 2], P, P);
      rail([xl + P / 2, wy, deck], [xr - P / 2, wy, deck], P, P);
      this.boxX(X, [cx, wy - 45, plateTop - 6], [I, Y, Z], [100, 122, 6], shade(frame, 1.25), o);
      const t = 22 * D2R, n = [0, -Math.cos(t), Math.sin(t)], up = [0, Math.sin(t), Math.cos(t)];   // n: wheel axis, towards the driver
      const baseLen = 200 * k + 30, E2 = [cx, wy + 60, plateTop], E1 = M.add(E2, M.scl(n, baseLen));
      this.prismX(X, [[E2[1], E2[2]], [E1[1], E1[2]], [E1[1], plateTop]], cx - 58, cx + 58, shade(frame, 1.1), o);   // wedge
      const wbC = M.add(M.add(E2, M.scl(n, baseLen / 2)), M.scl(up, 62));
      this.boxX(X, wbC, [n, I, up], [baseLen / 2, 62, 62], shade(metal, 0.8), o);                                    // the motor
      const wc = M.add(wbC, M.scl(n, baseLen / 2 + 70)), rimR = 150 * k + 20, rimCol = mix(pal.seat, pal.text, 0.2);
      this.tube(X.at(M.add(wbC, M.scl(n, baseLen / 2))), X.at(M.add(wc, M.scl(n, -14))), 22, pal.chrome);             // shaft and quick release
      const e2 = M.norm(M.cross(n, I));                                                                              // up in the wheel's plane
      for (const ang of [0, Math.PI, -Math.PI / 2]) {                                                                // spokes: left, right, down
        const dir = M.add(M.scl(I, Math.cos(ang)), M.scl(e2, Math.sin(ang))), len = rimR - 36;
        this.boxX(X, M.add(wc, M.scl(dir, 30 + len / 2)), [dir, M.cross(n, dir), n], [len / 2, 20, 5], shade(rimCol, 0.8), o);
      }
      this.torus(X.at(wc), X.dir(n), 22, 26, shade(rimCol, 0.65));                                                    // hub
      this.torus(X.at(wc), X.dir(n), rimR, 14, rimCol, pal.acc);                                                     // rim

      // pedal deck: the plate rests on the cross member at its foot and on a bar held by two posts at the front
      const pw = 150 * k + 40, zT = top + Lp * Math.sin(pr);
      for (const sg of [-1, 1]) rail([cx + sg * (pw - 25), pyF, top], [cx + sg * (pw - 25), pyF, zT - P], P, P);
      rail([cx - pw + 5, pyF, zT - P / 2], [cx + pw - 5, pyF, zT - P / 2], P, P);
      const Bp = [cx, pyB, top], Tp = [cx, pyF, zT], pu = M.norm(M.sub(Tp, Bp)), pn = M.cross(I, pu), Lr = M.len(M.sub(Tp, Bp));
      const pc = M.add(M.scl(M.add(Bp, Tp), 0.5), M.scl(pn, 5));
      this.boxX(X, pc, [I, pu, pn], [pw, Lr / 2, 5], shade(frame, 1.15), o);
      for (const dx of [-95 * k, 0, 95 * k]) {
        const at = (u, v) => M.add(pc, M.add([dx, 0, 0], M.add(M.scl(pu, u), M.scl(pn, v))));
        this.boxX(X, at(-Lr * 0.28, 15), [I, pu, pn], [22, 32, 10], shade(metal, 0.9), o);                           // pedal base
        this.tube(X.at(at(-Lr * 0.28, 25)), X.at(at(Lr * 0.16, 66)), 8, metal);                                     // arm
        this.boxX(X, at(Lr * 0.18, 70), [I, pu, pn], [dx === 0 ? 36 : 30, 50, 5], shade(metal, 1.3), o);             // pad
      }
    }

    /* the upper rig's centre of mass, with a dashed drop line to the platform's centre plane */
    drawCom(X) {
      if (!this.com) return;
      const pal = this.pal, c = X.at(this.com), foot = X.at([this.com[0], this.com[1], this.pivot[2]]);
      this.line(c, foot, rgb(pal.warn, 0.75), 1.2, [4, 4]);
      this.ring(foot, X.dir([0, 0, 1]), 26, 2, pal.warn);
      this.ring(X.at([0, 0, this.pivot[2]]), X.dir([0, 0, 1]), 14, 2, pal.acc);
      this.ball(c, 20, pal.warn);
      if (this.labels) this.text(c, "Centre of mass", pal.warn, { dx: 14, small: true });
    }

    /* a bucket seat: a shell swept from its side outline, bolsters, cushions and a headrest pad (moving frame) */
    seatX(X, cx, sy, zb, W, D, pal, alpha) {
      const p = 8 * D2R, r = 20 * D2R, Hb = 760 * D / 470, ts = 55, o = { alpha };
      const pU = [Math.cos(p), Math.sin(p)], pN = [-Math.sin(p), Math.cos(p)], rU = [-Math.sin(r), Math.cos(r)], rN = [Math.cos(r), Math.sin(r)];
      const at = (a, b, t = 1) => [a[0] + b[0] * t, a[1] + b[1] * t];
      const P0 = [sy - D / 2, zb], P1 = at(P0, pU, D), Fi = at(P1, pN, ts), Q = at(P0, rU, Hb), Ti = at(Q, rN, ts);
      const B0 = at(P0, rN, ts), den = pU[0] * rU[1] - pU[1] * rU[0];
      const J = at(Fi, pU, ((B0[0] - Fi[0]) * rU[1] - (B0[1] - Fi[1]) * rU[0]) / den);    // where the cushion meets the backrest
      const back = Math.hypot(Ti[0] - J[0], Ti[1] - J[1]), q = 1 + pN[0] * rN[0] + pN[1] * rN[1];
      const miter = d => at(J, [pN[0] + rN[0], pN[1] + rN[1]], d / q);
      const shell = mix(pal.seat, pal.text, 0.1), cushion = mix(pal.seat, pal.text, 0.22), bw = 72, xa = cx - W / 2, xb = cx + W / 2;
      this.prismX(X, [P0, P1, Fi, J, Ti, Q], xa, xb, shell, o);
      const tb = 95, Bt = at(J, rU, back * 0.62), bol = [Fi, J, Bt, at(Bt, rN, tb * 0.35), miter(tb), at(Fi, pN, tb * 0.55)];
      this.prismX(X, bol, xa, xa + bw, shell, o);
      this.prismX(X, bol, xb - bw, xb, shell, o);
      const tc = 38, Fc = at(Fi, pU, -25), Tc = at(J, rU, back - 150);
      this.prismX(X, [Fc, J, Tc, at(Tc, rN, tc), miter(tc), at(Fc, pN, tc)], xa + bw + 4, xb - bw - 4, cushion, o);
      const hr = at(at(Ti, rU, -75), rN, 20);
      this.boxX(X, [cx, hr[0], hr[1]], [[1, 0, 0], [0, rN[0], rN[1]], [0, rU[0], rU[1]]], [W * 0.2, 20, 55], cushion, o);
    }

    sceneSfx4(P, shown) {
      const s = this.sfx, pal = this.pal, act = P.act || [s.cfg.center, s.cfg.center, s.cfg.center, s.cfg.center];
      const center = s.cfg.center;
      const X = M.transform({ heave: shown.heave, pitch: shown.pitch, roll: shown.roll }, this.pivot);
      const N = M.transform({}, this.pivot);
      // neutral ghost of the frame
      const f = s.frame;
      const ghost = [[f.x0, f.y0, f.z], [f.x1, f.y0, f.z], [f.x1, f.y1, f.z], [f.x0, f.y1, f.z]];
      for (let i = 0; i < 4; i++) this.line(N.at(ghost[i]), N.at(ghost[(i + 1) % 4]), rgb(pal.mut, 0.35), 1, [5, 5]);
      this.cockpitParts(X, this.cockpitBox, pal);
      this.drawCom(X);
      for (const foot of s.feet) {                                   // mount plate: actuator to rail
        const sgn = foot[0] < (f.x0 + f.x1) / 2 ? 1 : -1;
        this.boxX(X, [foot[0] + sgn * 52, foot[1], f.z + 40], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [4, 72, 58], shade(pal.metal, 1.15));
      }
      const names = ["FL", "FR", "RL", "RR"], fb = this.frame.feedback;
      s.feet.forEach((foot, i) => {
        const ext = (act[i] - center) * this.mag + center;            // displayed extension (magnified on screen only)
        const top = X.at([foot[0], foot[1], s.hf]);                     // where the frame meets this actuator
        const cb = [top[0], top[1], 30 + ext];                              // bottom of the casing (rod exit)
        const ct = M.add(cb, [0, 0, s.casing]);
        this.box([foot[0], foot[1], 6], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [45, 45, 6], pal.frame);                  // floor foot
        this.tube([foot[0], foot[1], 12], cb, 15, pal.chrome);                                                       // moving rod
        this.box(M.scl(M.add(cb, ct), 0.5), [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [48, 48, s.casing / 2], pal.metal);    // 100x100 profile
        if (s.motorTop) this.box(M.add(ct, [0, 0, 70]), [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [40, 40, 70], shade(pal.metal, 0.75));
        this.ball(top, 18, pal.acc);
        if (fb && Number.isFinite(fb[i])) {                                                                          // reported position
          const fz = 30 + (fb[i] - center) * this.mag + center;
          this.ring([foot[0], foot[1], fz], [0, 0, 1], 30, 3, pal.ok);
        }
        if (this.labels) this.text(M.add(ct, [0, 0, s.motorTop ? 160 : 20]), `${names[i]} ${act[i].toFixed(1)}`, pal.text, { mono: true, center: true });
      });
    }

    sceneHex(P, shown) {
      const pal = this.pal, X = M.transform(shown, this.pivot), N = M.transform({}, this.pivot);
      // base plate through the motor positions
      const base = this.legs.map(L => [L.pv[0], L.pv[1], 4]);
      const ctr = base.reduce((s, p) => M.add(s, M.scl(p, 1 / base.length)), [0, 0, 0]);
      base.sort((a, b) => Math.atan2(a[0] - ctr[0], a[1] - ctr[1]) - Math.atan2(b[0] - ctr[0], b[1] - ctr[1]));
      this.face(base, pal.frame, { bias: -1e6, alpha: 0.9, edge: rgb(pal.grid, 0.9) });
      // neutral ghost of the top ring
      const ring0 = this.topRing.map(i => N.at(this.legs[i].up));
      for (let i = 0; i < ring0.length; i++) this.line(ring0[i], ring0[(i + 1) % ring0.length], rgb(pal.mut, 0.35), 1, [5, 5]);
      const tops = this.legs.map(L => X.at(L.up));
      // reach is judged on the true pose, never on the magnified drawing
      const T1 = M.transform(P.phys, this.pivot);
      const real = this.legs.map(L => (L.rotary ? M.solveCrank({ ...L }, T1.at(L.up)).reach : true));
      let worst = 0;
      const out = real.map((ok, i) => (ok ? 0 : i + 1)).filter(Boolean);
      this.legs.forEach((L, i) => {
        const T = tops[i];
        if (L.rotary) {
          const s = M.solveCrank(L, T);
          L.theta = s.theta;
          worst = Math.max(worst, s.reach ? s.rodError : 0);
          s.reach = real[i];
          const hub = M.add(L.pv, M.scl(L.ax, L.off));
          const motorC = M.sub(L.pv, M.scl(L.ax, 70)), side = M.norm(M.cross(L.ax, [0, 0, 1]));
          this.box(motorC, [L.ax, side, [0, 0, 1]], [70, 45, 45], pal.metal);
          this.tube([L.pv[0], L.pv[1], 0], [L.pv[0], L.pv[1], Math.max(0, L.pv[2] - 50)], 14, pal.frame);
          this.tube(hub, s.foot, 13, mix(pal.metal, pal.acc, 0.55));                      // crank arm
          this.ball(hub, 16, pal.metal);
          this.tube(s.foot, T, 7, s.reach ? mix(pal.chrome, pal.acc2, 0.35) : pal.warn);  // rod
          this.ball(s.foot, 12, pal.chrome); this.ball(T, 12, pal.chrome);
        } else {
          const len = M.len(M.sub(T, L.base)), dir = M.norm(M.sub(T, L.base));
          const sleeveEnd = M.add(L.base, M.scl(dir, L.mid * 0.55));
          this.tube(L.base, sleeveEnd, 26, pal.metal);
          this.tube(sleeveEnd, T, 14, pal.chrome);
          this.ball(L.base, 16, pal.metal); this.ball(T, 12, pal.chrome);
          if (this.labels) this.text(M.scl(M.add(L.base, T), 0.5), `${i + 1} ${(len - L.mid >= 0 ? "+" : "")}${(len - L.mid).toFixed(0)}`, pal.mut, { mono: true, small: true });
        }
        if (this.labels && L.rotary) this.text(L.pv, String(i + 1), pal.mut, { mono: true, small: true, dy: 18 });
      });
      // the top platform: profile between neighbouring top joints, a plate, posts up to the cockpit frame
      const ring = this.topRing.map(i => tops[i]), top0 = this.topRing.map(i => this.legs[i].up);
      this.face(ring, mix(pal.frame, pal.acc, 0.12), { alpha: 0.6, edge: rgb(pal.acc2, 0.85), lw: 1.1 });
      for (let i = 0; i < top0.length; i++) this.beamX(X, top0[i], top0[(i + 1) % top0.length], 40, 40, pal.frame, { edgeA: 0.3 });
      if (this.outline) this.face(this.outline.map(p => X.at(p)), pal.acc, { alpha: 0.08, edge: rgb(pal.acc, 0.5) });
      for (const [x, y] of this.posts || []) this.beamX(X, [x, y, this.pivot[2] + 20], [x, y, this.cockpitBox.z], 40, 40, pal.frame);
      this.cockpitParts(X, this.cockpitBox, pal);
      this.drawCom(X);
      this.reach = { worst, out };
    }

    /* the positive direction of one axis, drawn at the platform */
    axisHint(axis, shown) {
      const X = M.transform(shown, this.pivot), c = X.at(this.pivot), R = Math.min(260, this.radius * 0.32), col = this.pal.acc2;
      const words = { surge: "+ surge: forward", sway: "+ sway: right", heave: "+ heave: up", pitch: "+ pitch: front up",
        roll: "+ roll: right side up", yaw: "+ yaw: nose right" };
      const arrow = pts => {
        for (let i = 0; i + 1 < pts.length; i++) this.tube(pts[i], pts[i + 1], 6, col, { bias: 1e5 });
        const a = pts[pts.length - 2], b = pts[pts.length - 1], d = M.norm(M.sub(b, a));
        const side = M.norm(M.len(M.cross(d, this.basis.fwd)) > 1e-6 ? M.cross(d, this.basis.fwd) : [1, 0, 0]);
        for (const s of [-1, 1]) this.tube(b, M.add(b, M.add(M.scl(d, -R * 0.16), M.scl(side, s * R * 0.09))), 6, col, { bias: 1e5 });
        this.text(b, words[axis], col, { dx: 8, dy: -6 });
      };
      const lin = { surge: [0, 1, 0], sway: [1, 0, 0], heave: [0, 0, 1] }[axis];
      if (lin) return arrow([c, M.add(c, M.scl(X.dir(lin), R))]);
      const about = { pitch: [1, 0, 0], roll: [0, 1, 0], yaw: [0, 0, 1] }[axis];
      const u = { pitch: [0, 1, 0], roll: [1, 0, 0], yaw: [0, 1, 0] }[axis];
      const v = M.cross(about, u), sgn = axis === "yaw" ? -1 : 1, pts = [];
      for (let i = 0; i <= 10; i++) {
        const a = sgn * (i / 10) * 1.2 - 0.25;
        pts.push(M.add(c, X.dir(M.add(M.scl(u, R * Math.cos(a)), M.scl(v, R * Math.sin(a) * (axis === "roll" ? -1 : 1))))));
      }
      arrow(pts);
    }

    drawTexts(g) {
      if (this.o.tiny) return;
      for (const t of this.texts) {
        g.font = `${t.small ? 600 : 650} ${t.small ? 10 : 11}px ${t.mono ? MONO : "system-ui, sans-serif"}`;
        g.fillStyle = rgb(t.col, 0.95);
        const w = g.measureText(t.s).width;
        const x = t.A[0] + (t.dx || 0) - (t.center ? w / 2 : 0), y = t.A[1] + (t.dy || 0);
        g.fillStyle = rgb(this.pal.bg, 0.55); g.fillRect(x - 3, y - 10, w + 6, 14);
        g.fillStyle = rgb(t.col, 0.95); g.fillText(t.s, x, y);
      }
    }
    drawTriad(g) {
      if (this.w < 220) return;
      const o = [this.w - 30, this.h - 28], b = this.basis, L = 16;
      const axes = [[[1, 0, 0], "R", this.pal.acc2], [[0, 1, 0], "F", this.pal.ok], [[0, 0, 1], "U", this.pal.text]];
      g.lineWidth = 2; g.font = `600 9px ${MONO}`;
      for (const [v, n, col] of axes) {
        const x = M.dot(v, b.right), y = M.dot(v, b.up);
        g.strokeStyle = rgb(col, 0.9); g.beginPath(); g.moveTo(o[0], o[1]); g.lineTo(o[0] + x * L, o[1] - y * L); g.stroke();
        g.fillStyle = rgb(col, 0.95); g.fillText(n, o[0] + x * (L + 6) - 3, o[1] - y * (L + 6) + 3);
      }
    }

    /* the car's g-forces as a small g-g circle: up is acceleration, down braking, sideways cornering (2 g at the rim) */
    drawG(g, G) {
      const pal = this.pal, R = this.gR();
      const cx = this.w - (this.ui ? 60 : 8) - R, cy = this.h - (this.ui ? 10 : 8) - R;
      const at = (lat, lon) => [cx + Math.max(-2, Math.min(2, lat)) / 2 * R, cy - Math.max(-2, Math.min(2, lon)) / 2 * R];
      g.save();
      g.fillStyle = rgb(pal.bg, 0.6); g.beginPath(); g.arc(cx, cy, R + 3, 0, 7); g.fill();
      g.strokeStyle = rgb(pal.grid, G ? 0.95 : 0.5); g.lineWidth = 1;
      for (const k of [0.5, 1]) { g.beginPath(); g.arc(cx, cy, R * k, 0, 7); g.stroke(); }
      g.beginPath(); g.moveTo(cx - R, cy); g.lineTo(cx + R, cy); g.moveTo(cx, cy - R); g.lineTo(cx, cy + R); g.stroke();
      g.font = `650 10px ${MONO}`; g.textAlign = "center";
      if (G) {
        this.gTrail.push(at(G.lat, G.lon)); if (this.gTrail.length > 24) this.gTrail.shift();
        this.gTrail.forEach(([x, y], i) => { g.fillStyle = rgb(pal.acc, (i + 1) / this.gTrail.length * 0.35); g.beginPath(); g.arc(x, y, 2, 0, 7); g.fill(); });
        const [x, y] = at(G.lat, G.lon);
        g.fillStyle = rgb(pal.text); g.shadowColor = rgb(pal.acc); g.shadowBlur = 10; g.beginPath(); g.arc(x, y, 4, 0, 7); g.fill(); g.shadowBlur = 0;
        g.fillStyle = rgb(pal.text, 0.95); g.fillText(`${Math.hypot(G.lon, G.lat).toFixed(2)} g`, cx, cy - R - 7);
      } else {
        g.fillStyle = rgb(pal.mut, 0.8); g.fillText("g —", cx, cy - R - 7);
      }
      g.restore();
    }

    readout(P) {
      if (!this.ui) return;
      const f = this.frame, ph = P.phys, deg = v => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)}°`, mm = v => `${v >= 0 ? "+" : "−"}${Math.abs(v).toFixed(1)} mm`;
      const parts = this.kind === "sfx4"
        ? [["Pitch", deg(ph.pitch)], ["Roll", deg(ph.roll)], ["Heave", mm(ph.heave)]]
        : [["Pitch", deg(ph.pitch)], ["Roll", deg(ph.roll)], ["Yaw", deg(ph.yaw)], ["Heave", mm(ph.heave)], ["Surge", mm(ph.surge)], ["Sway", mm(ph.sway)]];
      const extra = [];
      if (this.mag > 1) extra.push(`<span class="vz-chip warn" title="The drawing exaggerates the movement so you can see it. The numbers and the real rig are true size. Switch to Real to see it as it will move.">Scaled ×${this.mag} on screen; numbers are real</span>`);
      if (this.kind === "sfx4" && P.scale != null && P.scale < 0.999) extra.push(`<span class="vz-chip warn">Stroke-limited ×${P.scale.toFixed(2)}</span>`);
      if (this.kind === "sfx4" && this.sfx.warning) extra.push('<span class="vz-chip warn">Not a rectangle: approximate</span>');
      if (this.kind !== "sfx4") {
        if (this.reach && this.reach.out.length) extra.push(`<span class="vz-chip warn">Leg ${this.reach.out.join(", ")} out of reach</span>`);
        if (f.mode === "out" || f.mode === "preview") extra.push('<span class="vz-chip" title="This is the pose sent to the 6DOF firmware. The firmware uses its own geometry, which may differ from this drawing.">Pose sent to the firmware; its geometry may differ</span>');
      }
      if (f.sub) extra.push(`<span class="vz-chip">${f.sub}</span>`);
      const html = `<div class="vz-nums">${parts.map(([k, v]) => `<span><small>${k}</small><b>${v}</b></span>`).join("")}</div>` +
        (extra.length ? `<div class="vz-chips">${extra.join("")}</div>` : "");
      if (html !== this._ro) { this._ro = html; this.ui.read.innerHTML = html; }
      // the readout keeps its own strip at the bottom (room for two rows of notes), clear of the g-force ring
      const right = this.gBand() ? 2 * this.gR() + 76 : 56, key = `${right}|${this.w}|${extra.length > 0}`;
      if (key !== this._readKey) {
        this._readKey = key;
        this.ui.read.style.right = right + "px";
        this.readH = this.ui.read.offsetHeight + 12;
      }
    }
  }

  window.RigView = RigView;
})();
