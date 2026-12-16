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

  /* ---------------------------------------------------------------- drawing with a depth buffer
     A view records its rig as polygons and lines in world space. One WebGL canvas, shared by every view on
     the page, draws them with a depth buffer, so each part hides exactly what is behind it from every
     angle, and the picture is copied into the view's own canvas between the floor and the labels.
     Without WebGL the same polygons are painted back to front instead (the old way, close enough). */
  const LIGHT = (() => { const l = [-0.35, -0.55, 0.9], n = Math.hypot(...l); return l.map(x => x / n); })();
  const GPU = (() => {
    let cv = null, gl = null, prog = null, vbo = null, A = null, U = null, dead = false, data = new Float32Array(1 << 16);
    const STRIDE = 11;                                   // position 3, normal 3, colour 4 (0..1), gloss 1 (-1 = unlit)
    const VS = `attribute vec3 p; attribute vec3 n; attribute vec4 c; attribute float s;
      uniform vec3 eye, R, Up, F; uniform vec3 V; uniform vec2 S; uniform vec2 NF;
      varying vec3 vn; varying vec4 vc; varying vec3 vw; varying float vs;
      void main() {
        vec3 q = p - eye; float z = max(dot(q, F), 1.0);
        float sx = V.y + dot(q, R) / z * V.x, sy = V.z - dot(q, Up) / z * V.x;
        gl_Position = vec4((sx / S.x * 2.0 - 1.0) * z, (1.0 - sy / S.y * 2.0) * z, (z * (NF.y + NF.x) - 2.0 * NF.y * NF.x) / (NF.y - NF.x), z);
        vn = n; vc = c; vw = p; vs = s;
      }`;
    const FS = `#ifdef GL_FRAGMENT_PRECISION_HIGH
      precision highp float;
      #else
      precision mediump float;
      #endif
      uniform vec3 eye, L; varying vec3 vn; varying vec4 vc; varying vec3 vw; varying float vs;
      void main() {
        vec3 col = vc.rgb;
        if (vs > -0.5) {
          vec3 nn = normalize(vn), v = normalize(eye - vw);
          if (dot(nn, v) < 0.0) nn = -nn;
          col = min(col * (0.5 + 0.55 * abs(dot(nn, L))), vec3(1.0));
          if (vs > 0.0) col += vec3(pow(max(dot(nn, normalize(L + v)), 0.0), 36.0) * vs);
        }
        gl_FragColor = vec4(min(col, vec3(1.0)) * vc.a, vc.a);
      }`;
    function init() {
      if (gl || dead) return !!gl;
      try {
        const make = aa => { cv = document.createElement("canvas"); return cv.getContext("webgl", { antialias: aa, alpha: true, premultipliedAlpha: true, depth: true, stencil: false, preserveDrawingBuffer: false }); };
        gl = make(true);
        if (!gl) { dead = true; return false; }
        // On a computer without graphics acceleration the browser draws WebGL in software: then skip the
        // smoothing and draw at one pixel per CSS pixel, which keeps it quick.
        const info = gl.getExtension("WEBGL_debug_renderer_info"), who = String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER) || "");
        api.soft = /swiftshader|llvmpipe|software|basic render/i.test(who);
        if (api.soft) gl = make(false) || gl;
        const sh = (t, src) => { const s = gl.createShader(t); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
        prog = gl.createProgram();
        gl.attachShader(prog, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FS)); gl.linkProgram(prog);
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
        A = Object.fromEntries(["p", "n", "c", "s"].map(k => [k, gl.getAttribLocation(prog, k)]));
        U = Object.fromEntries(["eye", "R", "Up", "F", "V", "S", "NF", "L"].map(k => [k, gl.getUniformLocation(prog, k)]));
        vbo = gl.createBuffer();
        cv.addEventListener("webglcontextlost", e => { e.preventDefault(); gl = null; });
        cv.addEventListener("webglcontextrestored", () => { gl = null; dead = false; });
        return true;
      } catch (e) {
        console.warn("Vektor rig view: no WebGL, painting instead", e);
        gl = null; dead = true; return false;
      }
    }
    let n = 0;                                            // floats written
    function room(k) { if (n + k > data.length) { const d = new Float32Array(Math.max(data.length * 2, n + k + 1024)); d.set(data.subarray(0, n)); data = d; } }
    function vert(p, nv, c, a, s) {
      data[n++] = p[0]; data[n++] = p[1]; data[n++] = p[2]; data[n++] = nv[0]; data[n++] = nv[1]; data[n++] = nv[2];
      data[n++] = c[0] / 255; data[n++] = c[1] / 255; data[n++] = c[2] / 255; data[n++] = a; data[n++] = s;
    }
    function polys(list) {                                // fans of triangles
      for (const q of list) {
        const v = q.v, k = v.length; room((k - 2) * 3 * STRIDE);
        const N = q.n, flat = N.length === 1;
        for (let i = 1; i + 1 < k; i++) for (const j of [0, i, i + 1]) vert(v[j], flat ? N[0] : N[j], q.c, q.a, q.s);
      }
    }
    function lines(list, view) {                          // each line becomes a thin strip that faces the camera
      const b = view.basis, f = view.focal, NO = [0, 0, 1];
      for (const L of list) {
        for (const [a, c] of view.dashes(L)) {
          const za = Math.max(1, M.dot(M.sub(a, b.eye), b.fwd)), zc = Math.max(1, M.dot(M.sub(c, b.eye), b.fwd)), d = M.sub(c, a);
          const sa = M.cross(d, M.sub(a, b.eye)), sc = M.cross(d, M.sub(c, b.eye)), la = M.len(sa), lc = M.len(sc);
          if (la < 1e-9 || lc < 1e-9) continue;
          const ha = L.w / 2 * za / f / la, hc = L.w / 2 * zc / f / lc;
          const a0 = M.add(a, M.scl(sa, ha)), a1 = M.sub(a, M.scl(sa, ha)), c0 = M.add(c, M.scl(sc, hc)), c1 = M.sub(c, M.scl(sc, hc));
          room(6 * STRIDE);
          for (const p of [a0, a1, c1, a0, c1, c0]) vert(p, NO, L.c, L.al, -1);
        }
      }
    }
    const api = {
      soft: false, copyMs: 0, ok: () => !!gl,
      draw(view, W, H, g) {
        if (!init()) return false;
        if (gl.isContextLost()) return false;
        if (cv.width < W || cv.height < H) { cv.width = Math.max(cv.width, W); cv.height = Math.max(cv.height, H); }
        const CH = cv.height, b = view.basis, eye = b.eye;
        // what goes in which pass: solid faces, lines, see-through faces (far to near), then hints drawn on top
        const solid = [], clear = [], lin = [], ovP = [], ovL = [];
        for (const q of view.polys) (q.ov ? ovP : q.a < 0.999 ? clear : solid).push(q);
        for (const L of view.lines) (L.ov ? ovL : lin).push(L);
        const depth = q => { let s = 0; for (const p of q.v) s += M.dot(M.sub(p, eye), b.fwd); return s / q.v.length; };
        clear.sort((p, q) => depth(q) - depth(p));
        n = 0;
        polys(solid); const nSolid = n / STRIDE;
        lines(lin, view); const nLin = n / STRIDE;
        polys(clear); const nClear = n / STRIDE;
        polys(ovP); lines(ovL, view); const nAll = n / STRIDE;
        // depth range from the scene itself keeps the depth buffer precise
        let zn = 1e9, zf = 1;
        for (let i = 0; i < n; i += STRIDE) {
          const z = (data[i] - eye[0]) * b.fwd[0] + (data[i + 1] - eye[1]) * b.fwd[1] + (data[i + 2] - eye[2]) * b.fwd[2];
          if (z < zn) zn = z; if (z > zf) zf = z;
        }
        zn = Math.max(1, zn * 0.9 - 5); zf = Math.max(zn + 10, zf * 1.05 + 5);
        gl.viewport(0, CH - H, W, H);
        gl.enable(gl.SCISSOR_TEST); gl.scissor(0, CH - H, W, H);
        gl.clearColor(0, 0, 0, 0); gl.clearDepth(1); gl.depthMask(true);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        if (nAll) {
          gl.useProgram(prog);
          gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
          gl.bufferData(gl.ARRAY_BUFFER, data.subarray(0, n), gl.STREAM_DRAW);
          const F = 4 * STRIDE;
          gl.enableVertexAttribArray(A.p); gl.vertexAttribPointer(A.p, 3, gl.FLOAT, false, F, 0);
          gl.enableVertexAttribArray(A.n); gl.vertexAttribPointer(A.n, 3, gl.FLOAT, false, F, 12);
          gl.enableVertexAttribArray(A.c); gl.vertexAttribPointer(A.c, 4, gl.FLOAT, false, F, 24);
          gl.enableVertexAttribArray(A.s); gl.vertexAttribPointer(A.s, 1, gl.FLOAT, false, F, 40);
          gl.uniform3fv(U.eye, eye); gl.uniform3fv(U.R, b.right); gl.uniform3fv(U.Up, b.up); gl.uniform3fv(U.F, b.fwd);
          gl.uniform3f(U.V, view.focal, view.cx, view.cy); gl.uniform2f(U.S, view.w, view.h); gl.uniform2f(U.NF, zn, zf);
          gl.uniform3fv(U.L, LIGHT);
          gl.disable(gl.CULL_FACE);
          gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL);
          gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          // solid faces sit a hair behind their own edges, so the outlines are never lost in the faces
          gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 2);
          if (nSolid) gl.drawArrays(gl.TRIANGLES, 0, nSolid);
          gl.disable(gl.POLYGON_OFFSET_FILL);
          gl.depthMask(false);
          if (nLin > nSolid) gl.drawArrays(gl.TRIANGLES, nSolid, nLin - nSolid);
          if (nClear > nLin) gl.drawArrays(gl.TRIANGLES, nLin, nClear - nLin);
          gl.disable(gl.DEPTH_TEST);
          if (nAll > nClear) gl.drawArrays(gl.TRIANGLES, nClear, nAll - nClear);
          gl.depthMask(true);
        }
        gl.disable(gl.SCISSOR_TEST);
        const t = performance.now();
        g.drawImage(cv, 0, 0, W, H, 0, 0, view.w, view.h);
        api.copyMs = performance.now() - t;           // with software WebGL this is where the drawing really happens
        return true;
      },
    };
    return api;
  })();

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

  const SPHERES = {};
  function unitSphere(la, lo) {
    const k = la + "x" + lo;
    if (!SPHERES[k]) {
      const G = [];
      for (let i = 0; i <= la; i++) {
        const th = i / la * Math.PI, row = [];
        for (let j = 0; j <= lo; j++) { const ph = j / lo * 2 * Math.PI; row.push([Math.sin(th) * Math.cos(ph), Math.sin(th) * Math.sin(ph), Math.cos(th)]); }
        G.push(row);
      }
      SPHERES[k] = G;
    }
    return SPHERES[k];
  }
  const IDENTITY = { at: p => p, dir: v => v };

  /* ---------------------------------------------------------------- upper-rig models from CAD imports
     A rig names its model by id (served at /api/upper_model); an import preview or the website hands the model
     itself. Loaded once per page and shared by every view. */
  const MODELS = {};
  function modelFor(ref) {
    if (!ref) return null;
    if (typeof ref === "object") return Array.isArray(ref.items) ? ref : null;
    if (typeof ref !== "string" || !/^[0-9a-f]{12}$/.test(ref)) return null;
    const m = MODELS[ref];
    if (m && typeof m === "object") return m;
    if (!m && typeof fetch === "function" && /^https?:/.test(location.protocol)) {
      MODELS[ref] = "loading";
      fetch("/api/upper_model?id=" + ref).then(r => (r.ok ? r.json() : null))
        .then(j => { MODELS[ref] = j && Array.isArray(j.items) ? j : "missing"; window.dispatchEvent(new CustomEvent("vk-model", { detail: ref })); })
        .catch(() => { MODELS[ref] = "missing"; });
    }
    return null;
  }

  /* ---------------------------------------------------------------- the view */
  class RigView {
    constructor(canvas, opts = {}) {
      this.c = canvas;
      this.o = Object.assign({ interactive: true, chrome: true, id: canvas.id || "rig" }, opts);
      this.cam = { az: VIEWS.iso[0], el: VIEWS.iso[1], zoom: 1, pan: [0, 0, 0], fov: 30 };
      this.mag = 1; this.motion = "real"; this.labels = true; this.cockpit = true; this.screens = true; this.showG = true; this.gTrail = [];
      window.addEventListener("vk-model", e => { if (this._cfg && this.rigKey && this.rigKey.includes(e.detail)) { this.rigKey = null; this.setRig(this._cfg); } });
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
          if (typeof s.screens === "boolean") this.screens = s.screens;
          if (typeof s.g === "boolean") this.showG = s.g;
        }
      } catch (_) { /* storage can be unavailable; defaults are fine */ }
    }
    save() {
      try {
        localStorage.setItem("vk.view." + this.o.id, JSON.stringify({ az: this.cam.az, el: this.cam.el, zoom: this.cam.zoom,
          motion: this.magChosen ? this.motion : undefined, labels: this.labels, cockpit: this.cockpit, screens: this.screens, g: this.showG }));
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
        ["cockpit", "Show or hide the upper rig (C)", '<path d="M7 20v-7c0-2 1-3 3-3h5M7 13h8l2-6"/><circle cx="17" cy="5" r="1.5"/>'],
        ["screens", "Show or hide the monitors and their stand (S)", '<rect x="2.5" y="6" width="6" height="8" rx="1"/><rect x="9" y="5" width="6" height="9" rx="1"/><rect x="15.5" y="6" width="6" height="8" rx="1"/><path d="M12 14v4M9 18h6"/>'],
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
        if (k === "screens") b.classList.toggle("hidden", !(this.model && this.model.screens));
        b.classList.toggle("on", (k === "labels" && this.labels) || (k === "cockpit" && this.cockpit) || (k === "screens" && this.screens) || (k === "g" && this.showG)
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
      else if (k === "cockpit") { this.cockpit = !this.cockpit; if (this.legs || this.sfx) this.fitStatic(); }
      else if (k === "screens") { this.screens = !this.screens; if (this.legs || this.sfx) this.fitStatic(); }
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
          4: () => this.command("top"), m: () => this.command("mag"), l: () => this.command("labels"), c: () => this.command("cockpit"), s: () => this.command("screens"), g: () => this.command("g"),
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
      const key = JSON.stringify(cfg) + "|" + (this.modelReady(cfg) ? "m" : "");
      if (key === this.rigKey) return;
      this.rigKey = key;
      this._cfg = cfg;
      this.kind = cfg.kind;
      // A 4DOF moves a few degrees at most, which is hard to see at true scale, so until you pick a
      // magnification it is drawn ×3 (on screen only, with a chip saying so). 6DOF rigs start at true scale.
      if (!this.magChosen) this.motion = cfg.kind === "sfx4" ? "scaled" : "real";
      this.mag = this.motion === "scaled" ? scaledMag(cfg.kind) : 1;
      this.syncTools();
      if (cfg.kind === "sfx4") this.buildSfx4(cfg);
      else this.buildHex(cfg);
      this.syncTools();                                  // the monitors button only when the model has monitors
      this.fitStatic();
      this.dirty = true;
    }

    modelReady(cfg) {
      const L = cfg.kind === "sfx4" ? cfg.layout : cfg.layout || {};
      const ref = L && L.cockpit && L.cockpit.model;
      return !!modelFor(ref);
    }
    /* where an upper-rig model sits: frame space from the model's own (x left, y up, z forward, from the middle
       of its frame and its bottom), stretched to the cockpit's length and width */
    placeModel(ck, cx, cy, z) {
      const m = modelFor(ck && ck.model);
      this.model = m;
      if (!m) { this.mbox = null; return; }
      const sz = m.size || {}, sx = ck.width > 0 && sz.width > 0 ? ck.width / sz.width : 1, sy = ck.length > 0 && sz.length > 0 ? ck.length / sz.length : 1;
      this.mbox = { cx, cy, z, sx, sy };
    }
    buildSfx4(cfg) {
      this.frontY = null; this.ps = 1;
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
      if (ck && ck.width > 0) { const mx = -(Number(ck.side) || 0); x0 = mx - ck.width / 2; x1 = mx + ck.width / 2; }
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
      this.placeModel(ck, -(Number(ck && ck.side) || 0), Number(ck && ck.forward) || 0, hf);
    }

    buildHex(cfg) {
      const lay = cfg.layout || {};
      let legs, outline = null;
      if (lay.preset === "custom") legs = M.hexLegs(lay.params);
      else if (lay.preset === "imported" && Array.isArray(lay.legs) && lay.legs.length >= 6) legs = lay.legs;
      else { legs = cfg.cad.legs; outline = cfg.cad.top_outline; }
      this.legs = legs.map(L => M.prepLeg({ ...L, rotary: L.rotary !== false && !!L.axis }));
      // motors, rods and joints drawn to the rig's own size: a desktop servo platform isn't a seat mover
      const rodAvg = legs.reduce((a, L) => a + M.len(M.sub(L.upper, L.lower)), 0) / Math.max(1, legs.length);
      this.ps = Math.max(0.2, Math.min(1.6, rodAvg / 320));
      this.frontY = Math.max(...legs.map(L => Math.max(L.pivot ? L.pivot[2] : L.lower[2], L.upper[2]))) + 40;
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
      this.placeModel(ck, ccx, ccy, hz);
    }

    fitStatic() {
      const pts = [], b = this.cockpitBox, tall = b.z + 80 + (this.cockpit ? 720 : 40);
      if (this.kind === "sfx4") {
        const s = this.sfx;
        for (const x of [b.x0, b.x1]) for (const y of [b.y0, b.y1]) for (const z of [0, Math.max(tall, 30 + s.cfg.center + s.casing + 160)]) pts.push([x, y, z]);
        for (const f of s.feet) pts.push([f[0] - 50, f[1] - 50, 0], [f[0] + 50, f[1] + 50, 0]);
      } else {
        for (const L of this.legs) pts.push(L.pv, L.up, [L.pv[0], L.pv[1], 0]);
        if (this.cockpit) for (const x of [b.x0, b.x1]) for (const y of [b.y0, b.y1]) pts.push([x, y, b.z], [x, y, tall]);
        else pts.push([0, this.frontY + 230, 0]);              // only the platform and its FRONT arrow
      }
      if (this.model && this.cockpit) for (const it of this.model.items) {
        if (it.g === "screens" && !this.screens) continue;
        for (const q of this.itemCorners(it)) pts.push(q);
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
    themeChanged() { this.pal = palette(this.c); this._cp = null; this.dirty = true; }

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
      this.polys = []; this.lines = []; this.texts = [];
      this.drawFloor(g);
      if (this.kind === "sfx4") this.sceneSfx4(P, shown); else this.sceneHex(P, shown);
      if (this.frame.highlight) this.axisHint(this.frame.highlight, shown);
      this._usedGL = GPU.draw(this, GPU.soft ? Math.round(r.width) : W, GPU.soft ? Math.round(r.height) : H, g);
      this.copyMs = this._usedGL ? GPU.copyMs : 0;
      if (!this._usedGL) this.paint(g);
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
      const key = [Math.round(this.cam.el * 2), sw, sh, this.rigKey, this.cockpit, this.screens].join("|");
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

    /* ---- primitives: polygons and lines in world space (see GPU above) */
    poly(v, col, o = {}) {
      this.polys.push({ v, n: o.n || [M.norm(M.cross(M.sub(v[1], v[0]), M.sub(v[2], v[0])))], c: col,
        a: o.alpha == null ? 1 : o.alpha, s: o.gloss || 0, ov: !!o.over });
    }
    line(a, b, col, w = 1, dash = null, over = false) {          // col: [r, g, b, alpha]
      this.lines.push({ a, b, c: col, al: col[3] == null ? 1 : col[3], w, dash, ov: over });
    }
    dashes(L) {                                                   // a dashed line as its visible pieces
      if (!L.dash) return [[L.a, L.b]];
      const A = this.proj(L.a), B = this.proj(L.b), len = Math.hypot(B[0] - A[0], B[1] - A[1]), per = L.dash[0] + L.dash[1], out = [];
      if (len < 1) return out;
      for (let s = 0; s < len; s += per) out.push([M.lerp(L.a, L.b, s / len), M.lerp(L.a, L.b, Math.min(1, (s + L.dash[0]) / len))]);
      return out;
    }
    /* a smooth surface from a grid of points P[i][j] with normals N[i][j], already in world space */
    grid(P, N, col, o = {}) {
      for (let i = 0; i + 1 < P.length; i++) for (let j = 0; j + 1 < P[i].length; j++)
        this.polys.push({ v: [P[i][j], P[i + 1][j], P[i + 1][j + 1], P[i][j + 1]], n: [N[i][j], N[i + 1][j], N[i + 1][j + 1], N[i][j + 1]],
          c: col, a: o.alpha == null ? 1 : o.alpha, s: o.gloss || 0, ov: !!o.over });
    }
    tube(a, b, rad, col, opts = {}) {
      const d = M.sub(b, a), L = M.len(d);
      if (L < 1e-6) return;
      const ax = M.scl(d, 1 / L), u = M.norm(M.cross(ax, Math.abs(ax[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0])), v = M.cross(ax, u);
      const K = opts.seg || (rad > 12 ? 16 : 12), P = [[], []], N = [[], []];
      for (let k = 0; k <= K; k++) {
        const t = k / K * 2 * Math.PI, r = M.add(M.scl(u, Math.cos(t)), M.scl(v, Math.sin(t)));
        P[0].push(M.add(a, M.scl(r, rad))); P[1].push(M.add(b, M.scl(r, rad))); N[0].push(r); N[1].push(r);
      }
      const o = { alpha: opts.alpha, gloss: opts.gloss == null ? 0.35 : opts.gloss, over: opts.over };
      this.grid(P, N, col, o);
      if (opts.round) { this.ball(a, rad, col, o); this.ball(b, rad, col, o); }        // rounded ends (arrows)
      else { this.poly(P[0].slice(0, K).reverse(), col, { ...o, n: [M.scl(ax, -1)] }); this.poly(P[1].slice(0, K), col, { ...o, n: [ax] }); }
    }
    ball(p, rad, col, opts = {}) {
      const U = unitSphere(rad > 14 ? 7 : 5, rad > 14 ? 12 : 9);
      const P = U.map(row => row.map(n => [p[0] + n[0] * rad, p[1] + n[1] * rad, p[2] + n[2] * rad]));
      this.grid(P, U, col, { alpha: opts.alpha, gloss: opts.gloss == null ? 0.45 : opts.gloss, over: opts.over });
    }
    face(pts, col, opts = {}) {
      const n = M.norm(M.cross(M.sub(pts[1], pts[0]), M.sub(pts[2], pts[0])));
      if (opts.cull && !this._recording && M.dot(n, M.sub(this.basis.eye, pts[0])) < 0) return;
      if (col) this.poly(pts, col, { n: [n], alpha: opts.alpha, over: opts.over });
      if (opts.edge) {
        const e = opts.edge, c = [e[0], e[1], e[2], (e[3] == null ? 1 : e[3]) * (opts.alpha == null ? 1 : Math.min(1, opts.alpha * 1.4))];
        for (let i = 0; i < pts.length; i++) this.line(pts[i], pts[(i + 1) % pts.length], c, opts.lw || 0.8, null, opts.over);
      }
    }
    box(c, ax, half, col, opts = {}) {      // ax: three unit vectors; half: half sizes along them
      const corner = (i, j, k) => M.add(c, M.add(M.scl(ax[0], half[0] * i), M.add(M.scl(ax[1], half[1] * j), M.scl(ax[2], half[2] * k))));
      const F = [[[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1]], [[-1, -1, 1], [-1, 1, 1], [1, 1, 1], [1, -1, 1]],
        [[-1, -1, -1], [-1, -1, 1], [1, -1, 1], [1, -1, -1]], [[-1, 1, -1], [1, 1, -1], [1, 1, 1], [-1, 1, 1]],
        [[-1, -1, -1], [-1, 1, -1], [-1, 1, 1], [-1, -1, 1]], [[1, -1, -1], [1, -1, 1], [1, 1, 1], [1, 1, -1]]];
      const edge = [...mix(col, [255, 255, 255], 0.3), opts.edgeA == null ? 0.4 : opts.edgeA];
      const flip = M.dot(M.cross(ax[0], ax[1]), ax[2]) > 0;        // the face lists are wound for left-handed axes
      for (const f of F) this.face((flip ? f.slice().reverse() : f).map(v => corner(...v)), col, { cull: true, edge, lw: 0.8, alpha: opts.alpha, over: opts.over });
    }
    /* a solid swept across x (xa..xb) from a side outline given as [y, z] points (moving frame) */
    prismX(X, prof, xa, xb, col, opts = {}) {
      let area = 0;
      for (let i = 0; i < prof.length; i++) { const a = prof[i], b = prof[(i + 1) % prof.length]; area += a[0] * b[1] - b[0] * a[1]; }
      const P = area < 0 ? prof.slice().reverse() : prof;           // counter-clockwise in (y, z): +x is outward
      const A = P.map(([y, z]) => X.at([xa, y, z])), B = P.map(([y, z]) => X.at([xb, y, z]));
      const o = { cull: true, edge: [...mix(col, [255, 255, 255], 0.3), opts.edgeA == null ? 0.3 : opts.edgeA], lw: 0.8, alpha: opts.alpha };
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
    /* a smooth ring (a wheel rim, a hub, a marker), with an optional accent arc at the top */
    torus(c, n, R, r, col, accent, opts = {}) {
      n = M.norm(n);
      const ref = Math.abs(n[2]) < 0.9 ? [0, 0, 1] : [0, 1, 0];
      const v = M.norm(M.sub(ref, M.scl(n, M.dot(ref, n)))), u = M.cross(v, n);       // v: up in the ring's plane
      const NB = R > 60 ? 48 : 24, NS = r > 10 ? 8 : 6, P = [], N = [], cols = [];
      for (let i = 0; i <= NB; i++) {
        const a = i / NB * 2 * Math.PI, rad = M.add(M.scl(u, Math.cos(a)), M.scl(v, Math.sin(a))), row = [], nrow = [];
        for (let j = 0; j <= NS; j++) {
          const b = j / NS * 2 * Math.PI, nn = M.add(M.scl(rad, Math.cos(b)), M.scl(n, Math.sin(b)));
          row.push(M.add(c, M.add(M.scl(rad, R), M.scl(nn, r)))); nrow.push(nn);
        }
        P.push(row); N.push(nrow); cols.push(accent && i / NB >= 0.23 && i / NB < 0.27 ? accent : col);
      }
      for (let i = 0; i < NB; i++) this.grid([P[i], P[i + 1]], [N[i], N[i + 1]], cols[i], { gloss: 0.3, alpha: opts.alpha, over: opts.over });
    }
    ring(c, n, rad, thick, col) { this.torus(c, n, rad, thick, col); }
    text(p, s, col, opts = {}) { this.texts.push({ p, s, col, ...opts }); }

    /* painting without WebGL: every polygon and line back to front */
    paint(g) {
      const b = this.basis, items = [];
      const zOf = pts => pts.reduce((s, p) => s + M.dot(M.sub(p, b.eye), b.fwd), 0) / pts.length;
      for (const q of this.polys) {
        const n = q.n.length === 1 ? q.n[0] : M.norm(q.n.reduce((s, x) => M.add(s, x), [0, 0, 0]));
        const k = 0.5 + 0.55 * Math.abs(M.dot(n, LIGHT)), Q = q.v.map(p => this.proj(p));
        items.push({ z: zOf(q.v) - (q.ov ? 1e9 : 0), f: g => {
          g.beginPath(); Q.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]))); g.closePath();
          g.fillStyle = rgb(shade(q.c, k), q.a); g.fill();
          if (q.v.length > 3 || q.n.length > 1) { g.strokeStyle = rgb(shade(q.c, k), q.a); g.lineWidth = 0.6; g.stroke(); }   // closes hairline seams
        } });
      }
      for (const L of this.lines) for (const [a, c] of this.dashes(L)) {
        const A = this.proj(a), B = this.proj(c);
        items.push({ z: (A[2] + B[2]) / 2 - 2 - (L.ov ? 1e9 : 0), f: g => {
          g.strokeStyle = rgb(L.c, L.al); g.lineWidth = L.w; g.lineCap = "round"; g.beginPath(); g.moveTo(A[0], A[1]); g.lineTo(B[0], B[1]); g.stroke();
        } });
      }
      items.sort((p, q) => q.z - p.z);
      for (const it of items) it.f(g);
    }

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
    /* Everything on the moving frame is one rigid piece: built once in frame space, then only moved. */
    record(fn) {
      const keep = [this.polys, this.lines, this.texts];
      this.polys = []; this.lines = []; this.texts = []; this._recording = true;
      try { fn(); } finally { this._recording = false; }
      const out = { polys: this.polys, lines: this.lines, texts: this.texts };
      [this.polys, this.lines, this.texts] = keep;
      return out;
    }
    emit(X, rec) {
      // move a recorded piece; points shared by neighbouring polygons are moved once
      const R = X.M || [[1, 0, 0], [0, 1, 0], [0, 0, 1]], pv = X.pivot || [0, 0, 0], tr = X.t || [0, 0, 0];
      const r0 = R[0], r1 = R[1], r2 = R[2], done = new Map(), dirs = new Map();
      const at = p => {
        let w = done.get(p);
        if (!w) {
          const x = p[0] - pv[0], y = p[1] - pv[1], z = p[2] - pv[2];
          w = [r0[0] * x + r0[1] * y + r0[2] * z + pv[0] + tr[0], r1[0] * x + r1[1] * y + r1[2] * z + pv[1] + tr[1], r2[0] * x + r2[1] * y + r2[2] * z + pv[2] + tr[2]];
          done.set(p, w);
        }
        return w;
      };
      const dir = n => {
        let w = dirs.get(n);
        if (!w) { w = [r0[0] * n[0] + r0[1] * n[1] + r0[2] * n[2], r1[0] * n[0] + r1[1] * n[1] + r1[2] * n[2], r2[0] * n[0] + r2[1] * n[1] + r2[2] * n[2]]; dirs.set(n, w); }
        return w;
      };
      for (const q of rec.polys) this.polys.push({ v: q.v.map(at), n: q.n.map(dir), c: q.c, a: q.a, s: q.s, ov: q.ov });
      for (const L of rec.lines) this.lines.push({ a: at(L.a), b: at(L.b), c: L.c, al: L.al, w: L.w, dash: L.dash, ov: L.ov });
      for (const t of rec.texts) this.texts.push({ ...t, p: at(t.p) });
    }
    cockpit3d(X, box, pal) {
      const key = JSON.stringify([box, this.cockpit, pal.seat, pal.frame, pal.metal, pal.chrome, pal.acc, pal.ok, pal.text]);
      if (!this._cp || this._cp.key !== key) this._cp = { key, rec: this.record(() => this.cockpitParts(IDENTITY, box, pal)) };
      this.emit(X, this._cp.rec);
    }
    /* The upper rig: an imported model part by part when it's aluminium profile, else Vektor's own drawing sized
       to it; the model's monitors and their stand either way (unless hidden). Built once, then only moved. */
    upper3d(X, pal) {
      const m = this.model, ext = !!(m && m.extrusion && this.cockpit);
      const key = JSON.stringify([this.cockpitBox, this.mbox, m && (m.name + m.items.length), this.cockpit, this.screens, pal.seat, pal.frame,
        pal.metal, pal.chrome, pal.acc, pal.ok, pal.text]);
      if (!this._cp || this._cp.key !== key) {
        this._cp = { key, rec: this.record(() => {
          this.cockpitParts(IDENTITY, ext ? Object.assign({}, this.cockpitBox, { markerOnly: true }) : this.cockpitBox, pal);
          if (m && this.cockpit) this.modelParts(m, pal, { frame: ext, screens: this.screens });
        }) };
      }
      this.emit(X, this._cp.rec);
    }
    /* model space (x left, y up, z forward from the frame's middle and bottom) to frame space */
    mAt(p) { const b = this.mbox; return [b.cx - p[0] * b.sx, b.cy + p[2] * b.sy, b.z + p[1]]; }
    mDir(d) { return [-d[0], d[2], d[1]]; }
    itemCorners(it) {
      if (!this.mbox) return [];
      if (it.t === "bar") { const r = Math.max(it.w, it.h) / 2; return [it.a, it.b].map(q => this.mAt(q)).flatMap(q => [M.add(q, [r, r, r]), M.sub(q, [r, r, r])]); }
      const out = [], c = this.mAt(it.c), ax = it.ax.map(d => this.mDir(d));
      for (const i of [-1, 1]) for (const j of [-1, 1]) for (const k of [-1, 1])
        out.push(M.add(c, M.add(M.scl(ax[0], i * it.half[0]), M.add(M.scl(ax[1], j * it.half[1]), M.scl(ax[2], k * it.half[2])))));
      return out;
    }
    /* world-axis box round an item (frame space): [lo, hi] */
    itemAabb(it) {
      const pts = this.itemCorners(it), lo = [1e9, 1e9, 1e9], hi = [-1e9, -1e9, -1e9];
      for (const p of pts) for (let i = 0; i < 3; i++) { lo[i] = Math.min(lo[i], p[i]); hi[i] = Math.max(hi[i], p[i]); }
      return [lo, hi];
    }
    modelParts(m, pal, show) {
      const alu = mix([182, 188, 197], pal.metal, 0.12), dark = [30, 33, 40];
      const seat = m.items.find(it => it.k === "seat");
      const toward = seat ? M.scl(M.add(...this.itemAabb(seat)), 0.5) : [this.mbox.cx, this.mbox.cy - 400, this.mbox.z + 600];
      for (const it of m.items) {
        if (it.g === "screens" ? !show.screens : !show.frame) continue;
        if (it.t === "bar") { this.profile(this.mAt(it.a), this.mAt(it.b), it.w, it.h, this.mDir(it.u), it.s || 40, alu); continue; }
        const c = this.mAt(it.c), ax = it.ax.map(d => this.mDir(d)), h = it.half;
        const [lo, hi] = this.itemAabb(it);
        switch (it.k) {
          case "screen": this.monitor(c, ax, h, toward, pal); break;
          case "seat": {
            const depth = hi[1] - lo[1], W = Math.max(420, Math.min(620, hi[0] - lo[0])), D = Math.max(360, Math.min(560, (depth + 60) / 1.5676));
            const Hb = 780 * D / 470, hipY = lo[1] + Hb * Math.sin(20 * D2R) + 14;
            this.seatX(IDENTITY, (lo[0] + hi[0]) / 2, hipY + D / 2 - 60, lo[2], W, D, pal);
            break;
          }
          case "wheel": this.wheelAt(c, ax, h, pal); break;
          case "wheelbase": this.box(c, ax, h, shade(pal.metal, 0.75), { edgeA: 0.15 }); break;
          case "pedals": this.pedalsAt(lo, hi, pal); break;
          case "shifter": case "handbrake": this.leverAt(lo, hi, it.k, pal); break;
          case "accessory": this.box(c, ax, h, dark, { edgeA: 0.12 }); break;
          case "plate": if (it.poly) this.slab(c, ax, it.poly, h[2], shade(alu, 0.85)); else this.box(c, ax, h, shade(alu, 0.85), { edgeA: 0.12 }); break;
          case "frame": if (show.frame) this.box(c, ax, h, pal.frame, { edgeA: 0.15 }); break;
          default: this.box(c, ax, h, shade(pal.metal, 1.1), { edgeA: 0.12 });
        }
      }
    }
    /* A length of T-slot aluminium profile, a to b: its true section (w along u, h across), a slot in the middle of
       every pitch s on each face, the centre bore on the cut ends. Shaded like anodised aluminium, no outlines. */
    profile(a, b, w, h, u, s, col) {
      const d = M.sub(b, a), L = M.len(d);
      if (L < 1) return;
      const ax = M.scl(d, 1 / L);
      u = M.sub(u, M.scl(ax, M.dot(u, ax)));
      u = M.len(u) > 1e-6 ? M.norm(u) : M.norm(M.cross(ax, Math.abs(ax[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0]));
      const v = M.cross(ax, u), slot = s <= 20 ? 6 : s <= 30 ? 8 : 10, dep = s <= 20 ? 3.5 : 5.5;
      const P = (x, y, t) => M.add(t ? b : a, M.add(M.scl(u, x), M.scl(v, y)));
      const groove = shade(col, 0.55), o = { gloss: 0.4 };
      // the outline, counter-clockwise in (u, v), with a notch for every slot
      const sides = [[[-w / 2, -h / 2], [1, 0], w, [0, -1]], [[w / 2, -h / 2], [0, 1], h, [1, 0]], [[w / 2, h / 2], [-1, 0], w, [0, 1]], [[-w / 2, h / 2], [0, -1], h, [-1, 0]]];
      const pts = [];
      for (const [o0, t, len, n] of sides) {
        pts.push({ p: o0, n, g: false });
        const k = Math.max(1, Math.round(len / s));
        for (let i = 0; i < k; i++) {
          const c = (i + 0.5) * len / k, A = c - slot / 2, B = c + slot / 2, at = (q, inset) => [o0[0] + t[0] * q - n[0] * inset, o0[1] + t[1] * q - n[1] * inset];
          pts.push({ p: at(A, 0), n: [-t[0], -t[1]], g: true }, { p: at(A, dep), n, g: true }, { p: at(B, dep), n: t, g: true }, { p: at(B, 0), n, g: false });
        }
      }
      // sides along the bar: each outline edge swept from a to b (the edge's own outward normal)
      for (let i = 0; i < pts.length; i++) {
        const p0 = pts[i].p, p1 = pts[(i + 1) % pts.length].p, e = [p1[0] - p0[0], p1[1] - p0[1]], el = Math.hypot(e[0], e[1]);
        if (el < 1e-6) continue;
        const n2 = [e[1] / el, -e[0] / el], n3 = M.add(M.scl(u, n2[0]), M.scl(v, n2[1]));
        this.poly([P(p0[0], p0[1], 0), P(p1[0], p1[1], 0), P(p1[0], p1[1], 1), P(p0[0], p0[1], 1)], pts[i].g ? groove : col, { n: [n3], ...o });
      }
      // the cut ends: a solid core and the ring round it between the slots, then the dark centre bore(s)
      const cap = (t, sgn) => {
        const nrm = M.scl(ax, sgn), quad = (x0, y0, x1, y1) => {
          const q = [P(x0, y0, t), P(x1, y0, t), P(x1, y1, t), P(x0, y1, t)];
          this.poly(sgn > 0 ? q : q.reverse(), shade(col, 0.9), { n: [nrm], ...o });
        };
        quad(-w / 2 + dep, -h / 2 + dep, w / 2 - dep, h / 2 - dep);
        for (const [o0, tt, len, n] of sides) {
          const k = Math.max(1, Math.round(len / s)), cuts = [0];
          for (let i = 0; i < k; i++) { const c = (i + 0.5) * len / k; cuts.push(c - slot / 2, c + slot / 2); }
          cuts.push(len);
          for (let i = 0; i + 1 < cuts.length; i += 2) {
            const qa = Math.max(cuts[i], 0), qb = Math.min(cuts[i + 1], len);
            if (qb - qa < 0.5) continue;
            const A0 = [o0[0] + tt[0] * qa, o0[1] + tt[1] * qa], B0 = [o0[0] + tt[0] * qb - n[0] * dep, o0[1] + tt[1] * qb - n[1] * dep];
            quad(Math.min(A0[0], B0[0]), Math.min(A0[1], B0[1]), Math.max(A0[0], B0[0]), Math.max(A0[1], B0[1]));
          }
        }
        const nb = Math.max(1, Math.round(w / s)), mb = Math.max(1, Math.round(h / s)), r = Math.min(w / nb, h / mb) * 0.11;
        for (let i = 0; i < nb; i++) for (let j = 0; j < mb; j++) {
          const cx = -w / 2 + (i + 0.5) * w / nb, cy = -h / 2 + (j + 0.5) * h / mb, ring = [];
          for (let q = 0; q < 10; q++) { const ang = q / 10 * 2 * Math.PI; ring.push(M.add(P(cx + r * Math.cos(ang), cy + r * Math.sin(ang), t), M.scl(nrm, 0.4))); }
          this.poly(sgn > 0 ? ring : ring.reverse(), [16, 18, 22], { n: [nrm] });
        }
      };
      cap(0, -1); cap(1, 1);
    }
    /* a flat plate cut to its real outline (a gusset, a bracket): the outline in its own axes, extruded */
    slab(c, ax, poly, t, col) {
      const P = (q, s) => M.add(c, M.add(M.scl(ax[0], q[0]), M.add(M.scl(ax[1], q[1]), M.scl(ax[2], s * t))));
      const o = { gloss: 0.35 };
      this.poly(poly.map(q => P(q, 1)), col, { n: [ax[2]], ...o });
      this.poly(poly.map(q => P(q, -1)), col, { n: [M.scl(ax[2], -1)], ...o });
      for (let i = 0; i < poly.length; i++) {
        const a = poly[i], b = poly[(i + 1) % poly.length], e = [b[0] - a[0], b[1] - a[1]], l = Math.hypot(e[0], e[1]);
        if (l < 1e-6) continue;
        let n = M.add(M.scl(ax[0], e[1] / l), M.scl(ax[1], -e[0] / l));
        const mid = M.scl(M.add(P(a, 0), P(b, 0)), 0.5);
        if (M.dot(n, M.sub(mid, c)) < 0) n = M.scl(n, -1);
        this.poly([P(a, -1), P(b, -1), P(b, 1), P(a, 1)], shade(col, 0.9), { n: [n], ...o });
      }
    }
    /* a monitor: dark bezel, the glass on the side facing the driver, and a mounting block behind */
    monitor(c, ax, h, toward, pal) {
      let n = ax[2];
      if (M.dot(n, M.sub(toward, c)) < 0) n = M.scl(n, -1);
      const wdir = ax[0], hdir = M.cross(n, wdir), d = Math.min(h[2], 45);
      const body = M.sub(c, M.scl(n, h[2] - d));                        // a thin panel at the front of its box
      this.box(body, [wdir, hdir, n], [h[0], h[1], d], [36, 39, 46], { edgeA: 0.1 });
      const bz = Math.min(18, h[1] * 0.06), f = M.add(body, M.scl(n, d + 0.6)), q = (x, y) => M.add(f, M.add(M.scl(wdir, x), M.scl(hdir, y)));
      const gx = h[0] - bz, gy = h[1] - bz;
      this.poly([q(-gx, -gy), q(gx, -gy), q(gx, gy), q(-gx, gy)], [12, 16, 24], { n: [n], gloss: 0.75 });
      this.box(M.sub(body, M.scl(n, d + 18)), [wdir, hdir, n], [Math.min(110, h[0] * 0.25), Math.min(110, h[1] * 0.35), 18], shade(pal.metal, 0.8), { edgeA: 0.1 });
    }
    /* a steering wheel in its box: round rim, or a formula wheel when the box is much wider than tall */
    wheelAt(c, ax, h, pal) {
      let n = ax[2];
      if (n[1] > 0) n = M.scl(n, -1);                                   // the face looks back at the driver
      const wd = ax[0], hd = M.cross(n, wd), rimCol = mix(pal.seat, pal.text, 0.2);
      if (h[0] / Math.max(1, h[1]) < 1.35) {
        const R = Math.min(h[0], h[1]) * 0.9;
        this.torus(c, n, R, Math.max(10, R * 0.09), rimCol);
        for (const ang of [0, Math.PI, -Math.PI / 2]) {
          const dir = M.add(M.scl(wd, Math.cos(ang)), M.scl(hd, Math.sin(ang)));
          this.box(M.add(c, M.scl(dir, R / 2)), [dir, M.cross(n, dir), n], [R / 2 - 10, 18, 5], shade(rimCol, 0.8));
        }
      } else {
        this.box(c, [wd, hd, n], [h[0] * 0.62, h[1] * 0.72, Math.max(10, h[2] * 0.35)], shade(rimCol, 0.75), { edgeA: 0.12 });
        for (const sg of [-1, 1]) this.tube(M.add(c, M.add(M.scl(wd, sg * h[0] * 0.82), M.scl(hd, -h[1] * 0.85))),
          M.add(c, M.add(M.scl(wd, sg * h[0] * 0.82), M.scl(hd, h[1] * 0.85))), Math.max(12, h[0] * 0.08), rimCol, { gloss: 0.15 });
      }
      this.tube(c, M.sub(c, M.scl(n, h[2] + 40)), 20, pal.chrome);     // quick release to the base
    }
    /* a pedal set in its box: a base plate and three pedals, arm and pad, leaning back towards the driver */
    pedalsAt(lo, hi, pal) {
      const I = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1], cx = (lo[0] + hi[0]) / 2, W = hi[0] - lo[0], D = hi[1] - lo[1], H = hi[2] - lo[2];
      this.box([cx, (lo[1] + hi[1]) / 2, lo[2] + 5], [I, Y, Z], [W / 2, D / 2, 5], shade(pal.frame, 1.2), { edgeA: 0.15 });
      for (const k of [-1, 0, 1]) {
        const x = cx + k * W * 0.3, foot = [x, lo[1] + D * 0.7, lo[2] + 12], top = [x, lo[1] + D * 0.22, hi[2] - 20];
        this.box([x, lo[1] + D * 0.72, lo[2] + 30], [I, Y, Z], [Math.min(28, W * 0.08), Math.min(60, D * 0.2), 22], shade(pal.metal, 0.9));
        this.tube(foot, top, 8, pal.metal);
        const up = M.norm(M.sub(top, foot)), nrm = M.norm(M.cross(I, up));
        this.box(top, [I, up, nrm], [k === 0 ? 40 : 32, Math.min(55, H * 0.22), 5], shade(pal.metal, 1.3));
      }
    }
    /* a shifter or handbrake: a base and a lever with a grip */
    leverAt(lo, hi, kind, pal) {
      const I = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1], c = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]], H = hi[2] - lo[2];
      const bw = Math.min(60, (hi[0] - lo[0]) / 2), bd = Math.min(90, (hi[1] - lo[1]) / 2), bh = Math.min(40, H * 0.25);
      this.box(M.add(c, [0, 0, bh]), [I, Y, Z], [bw, bd, bh], [34, 37, 44], { edgeA: 0.1 });
      const tip = M.add(c, kind === "handbrake" ? [0, -Math.min(140, bd * 1.4), H] : [0, 0, H]);
      this.tube(M.add(c, [0, 0, bh * 2]), tip, kind === "handbrake" ? 10 : 7, pal.chrome);
      if (kind === "handbrake") this.tube(M.sub(tip, M.scl(M.norm(M.sub(tip, c)), 90)), tip, 16, [30, 32, 38], { gloss: 0.1 });
      else this.ball(tip, 20, [30, 32, 38]);
    }
    cockpitParts(X, box, pal, alpha = 1) {
      const { x0, x1, y0, y1, z } = box, L = y1 - y0, W = x1 - x0, cx = (x0 + x1) / 2;
      const P = 40, H = 80, zc = z + H / 2, top = z + H, xl = x0 + P / 2, xr = x1 - P / 2;
      const frame = pal.frame, metal = pal.metal, k = Math.max(0.75, Math.min(1, L / 1400));
      const I = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1], o = { alpha };
      const rail = (a, b, w = P, h = H, col = frame) => this.beamX(X, a, b, w, h, col, o);
      const D = 470 * k, sy = y0 + L * 0.27, wy = y0 + L * 0.665;           // seat pan depth and centre, wheel deck
      const pr = 40 * D2R, Lp = 300 * k, pyF = y1 - P / 2, pyB = pyF - Lp * Math.cos(pr) - P / 2;   // pedal plate
      if (!this.cockpit || box.markerOnly) {                                         // upper rig hidden: just say where forward is
        const hid = !this.cockpit && this.frontY != null, yA = hid ? this.frontY : y1, zA = hid ? 6 : z + 6, ax0 = hid ? 0 : cx;
        const k = hid ? Math.max(0.35, Math.min(1, this.ps || 1)) : 1;
        const fa = X.at([ax0, yA + 50 * k, zA]), fb = X.at([ax0, yA + 210 * k, zA]);
        this.tube(fa, fb, 9 * k, pal.ok, { round: true });
        for (const sg of [-1, 1]) this.tube(fb, X.at([ax0 + sg * 40 * k, yA + 160 * k, zA]), 9 * k, pal.ok, { round: true });
        this.text(fb, "FRONT", pal.ok, { dx: 10, small: true });
        return;
      }
      rail([xl, y0, zc], [xl, y1, zc]);
      rail([xr, y0, zc], [xr, y1, zc]);
      const want = [y0 + P / 2, y1 - P / 2, ...(box.rows || []), sy - D * 0.3, sy + D * 0.3, pyB].sort((p, q) => p - q), cross = [];
      for (const y of want) if (!cross.length || y - cross[cross.length - 1] > P * 1.6) cross.push(y);
      for (const y of cross) rail([xl + P / 2, y, zc], [xr - P / 2, y, zc]);
      const fa = X.at([cx, y1 + 50, z + 6]), fb = X.at([cx, y1 + 210, z + 6]);       // FRONT marker ahead of the frame
      this.tube(fa, fb, 9, pal.ok, { round: true });
      for (const sg of [-1, 1]) this.tube(fb, X.at([cx + sg * 40, y1 + 160, z + 6]), 9, pal.ok, { round: true });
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
      this.line(c, foot, [...pal.warn, 0.75], 1.2, [4, 4]);
      this.ring(foot, X.dir([0, 0, 1]), 26, 2, pal.warn);
      this.ring(X.at([0, 0, this.pivot[2]]), X.dir([0, 0, 1]), 14, 2, pal.acc);
      this.ball(c, 20 * Math.min(1, this.ps || 1), pal.warn);
      if (this.labels) this.text(c, "Centre of mass", pal.warn, { dx: 14, small: true });
    }

    /* A one-piece racing bucket seat: a shell lofted along the side profile (cushion, rounded hip, backrest,
       head) whose side bolsters rise and fall where a real seat's do, a padded insert on the cushion and on the
       back, harness slots, and a bracket down to each slider. Smooth surfaces, true scale, moving frame. */
    seatX(X, cx, sy, zb, W, D, pal, alpha = 1) {
      const k = D / 470, th = 14, p = 9 * D2R, r = 20 * D2R, o = { alpha, gloss: 0.12 };
      const pU = [Math.cos(p), Math.sin(p)], rU = [-Math.sin(r), Math.cos(r)];
      const Lpan = D - 60, Hb = 780 * k, rc = 90 * k, hip = [sy - D / 2 + 60, zb + th + 4];
      const at2 = (a, d, t) => [a[0] + d[0] * t, a[1] + d[1] * t];
      const Fr = at2(hip, pU, Lpan), A = at2(hip, pU, rc), B = at2(hip, rU, rc), Tp = at2(hip, rU, Hb);
      // the centre line of the seating surface from the front edge to the top: straight, a rounded hip, straight
      const pts = [], roll = 22 * k;                                  // the cushion's front edge rolls down over a small radius
      for (let i = 3; i >= 1; i--) { const a = i / 3 * 65 * D2R; pts.push([Fr[0] + roll * Math.sin(a), Fr[1] - roll * (1 - Math.cos(a))]); }
      for (let i = 0; i < 11; i++) pts.push(at2(Fr, [A[0] - Fr[0], A[1] - Fr[1]], i / 11));
      for (let i = 0; i < 7; i++) { const t = i / 7, a = (1 - t) * (1 - t), b = 2 * (1 - t) * t, c = t * t; pts.push([a * A[0] + b * hip[0] + c * B[0], a * A[1] + b * hip[1] + c * B[1]]); }
      for (let i = 0; i <= 22; i++) pts.push(at2(B, [Tp[0] - B[0], Tp[1] - B[1]], i / 22));
      const S = [0];
      for (let i = 1; i < pts.length; i++) S.push(S[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
      const sHip = S[3 + 11 + 3];
      // shape along the seat, from the front edge (-1) through the hip (0) to the top (1):
      // [where, half width as a share of W/2, bolster height mm, share of the width that is flat]
      const KEYS = [[-1, 0.88, 52, 0.5], [-0.75, 0.92, 80, 0.52], [-0.4, 0.97, 96, 0.55], [0, 1, 125, 0.56], [0.3, 1, 148, 0.58],
        [0.56, 0.95, 112, 0.6], [0.68, 0.86, 74, 0.62], [0.77, 0.62, 40, 0.7], [0.87, 0.62, 58, 0.64], [0.95, 0.58, 42, 0.67], [1, 0.5, 20, 0.76]];
      const shape = w => {                                            // a smooth curve through the keys (Catmull-Rom)
        let i = 0;
        while (i < KEYS.length - 2 && w > KEYS[i + 1][0]) i++;
        const a = KEYS[i], b = KEYS[i + 1], a0 = KEYS[Math.max(0, i - 1)], b1 = KEYS[Math.min(KEYS.length - 1, i + 2)];
        const t = Math.max(0, Math.min(1, (w - a[0]) / (b[0] - a[0]))), h = b[0] - a[0];
        const out = [1, 2, 3].map(c => {
          const m0 = (b[c] - a0[c]) / Math.max(1e-6, b[0] - a0[0]) * h, m1 = (b1[c] - a[c]) / Math.max(1e-6, b1[0] - a[0]) * h;
          const t2 = t * t, t3 = t2 * t;
          return (2 * t3 - 3 * t2 + 1) * a[c] + (t3 - 2 * t2 + t) * m0 + (-2 * t3 + 3 * t2) * b[c] + (t3 - t2) * m1;
        });
        return [out[0], out[1] * k, out[2]];
      };
      const st = pts.map(([y, z], i) => {
        const j0 = Math.max(0, i - 1), j1 = Math.min(pts.length - 1, i + 1);
        let ty = pts[j1][0] - pts[j0][0], tz = pts[j1][1] - pts[j0][1]; const l = Math.hypot(ty, tz) || 1; ty /= l; tz /= l;
        const d = S[i] - sHip, w = d < 0 ? d / (sHip - S[3]) : d / (S[S.length - 1] - sHip);
        return { y, z, n: [tz, -ty], w: Math.max(-1, w), d };        // n: towards the person in the seat
      });
      // one cross-section: a flat middle and two bolsters, each a quarter ellipse rising to the bolster's top
      const SECT = [];
      for (let j = 0; j <= 7; j++) SECT.push([-1, j / 7]);
      for (let j = 0; j <= 8; j++) SECT.push([0, -1 + 2 * j / 8]);
      for (let j = 0; j <= 7; j++) SECT.push([1, j / 7]);
      const sect = (s, x) => {
        const [hw0, wing, c0] = shape(s.w), hw = hw0 * W / 2, f = c0 * hw;
        if (x[0] === 0) return [x[1] * f, 0];
        const ph = (1 - x[1]) * Math.PI / 2;                          // x[1] = 1 at the flat edge, 0 at the bolster top
        return [x[0] * (f + (hw - f) * Math.sin(ph)), wing * (1 - Math.cos(ph))];
      };
      const local = (s, lx, h) => [cx + lx, s.y + s.n[0] * h, s.z + s.n[1] * h];
      const order = [...SECT.slice(0, 8), ...SECT.slice(8, 17).slice(1, -1), ...SECT.slice(17).reverse()];   // left top to right top
      const G = st.map(s => order.map(x => { const [lx, h] = sect(s, x); return local(s, lx, h); }));
      const norms = grid => grid.map((row, i) => row.map((_, j) => {
        const a = grid[Math.min(grid.length - 1, i + 1)][j], b = grid[Math.max(0, i - 1)][j];
        const c = row[Math.min(row.length - 1, j + 1)], d = row[Math.max(0, j - 1)];
        let n = M.norm(M.cross(M.sub(a, b), M.sub(c, d)));
        const ref = [0, st[i].n[0], st[i].n[1]];
        return M.dot(n, ref) < 0 ? M.scl(n, -1) : n;
      }));
      const NI = norms(G), GO = G.map((row, i) => row.map((q, j) => M.sub(q, M.scl(NI[i][j], th))));
      const world = grid => grid.map(row => row.map(q => X.at(q))), wn = grid => grid.map(row => row.map(n => X.dir(n)));
      const shell = mix(pal.seat, pal.text, 0.13), pad = mix(pal.seat, pal.text, 0.24), dark = shade(pal.seat, 0.55);
      this.grid(world(G), wn(NI), shell, o);
      this.grid(world(GO), wn(NI.map(r => r.map(n => M.scl(n, -1)))), shade(shell, 0.85), o);
      // the shell's thickness along its edges: both bolster tops, the front edge and the top edge
      const rim = (a, b) => this.poly([X.at(a[0]), X.at(a[1]), X.at(b[1]), X.at(b[0])], shell, o);
      const last = G[0].length - 1;
      for (let i = 0; i + 1 < G.length; i++) for (const j of [0, last]) rim([G[i][j], GO[i][j]], [G[i + 1][j], GO[i + 1][j]]);
      for (const i of [0, G.length - 1]) for (let j = 0; j < last; j++) rim([G[i][j], GO[i][j]], [G[i][j + 1], GO[i][j + 1]]);

      // padded inserts on the cushion and on the back: a soft crown that stands a little proud of the shell
      const insert = (w0, w1) => {
        const rows = st.filter(s => s.w >= w0 && s.w <= w1);
        if (rows.length < 2) return;
        const P = [], N = [], base = [];
        rows.forEach((s, i) => {
          const [hw0, , c0] = shape(s.w), v = rows.length > 1 ? i / (rows.length - 1) : 0.5;
          const corner = Math.pow(Math.max(0, 1 - Math.pow(Math.abs(2 * v - 1), 5)), 1 / 5);   // rounded corners seen from above
          const xm = c0 * hw0 * W / 2 * 0.92 * (0.55 + 0.45 * corner), lift = Math.sqrt(corner);
          const row = [], brow = [];
          for (let j = 0; j <= 10; j++) {
            const u = -1 + 2 * j / 10, crown = Math.pow(Math.max(0, 1 - Math.pow(Math.abs(u), 4)), 0.5);
            row.push(local(s, u * xm, (3 + 26 * crown * lift) * k)); brow.push(local(s, u * xm, 0));
          }
          P.push(row); base.push(brow);
        });
        const NP = norms(P);
        this.grid(world(P), wn(NP), pad, o);
        for (let i = 0; i + 1 < P.length; i++) for (const j of [0, 10]) rim([P[i][j], base[i][j]], [P[i + 1][j], base[i + 1][j]]);
        for (const i of [0, P.length - 1]) for (let j = 0; j < 10; j++) rim([P[i][j], base[i][j]], [P[i][j + 1], base[i][j + 1]]);
      };
      insert(-0.93, -0.1);
      insert(0.1, 0.56);
      // harness slots at shoulder height
      const sl = st.reduce((b, s) => (Math.abs(s.w - 0.63) < Math.abs(b.w - 0.63) ? s : b));
      const tan = [0, -sl.n[1], sl.n[0]];
      for (const sg of [-1, 1]) this.boxX(X, local(sl, sg * 58 * k, 3), [[1, 0, 0], tan, [0, sl.n[0], sl.n[1]]], [11, 30 * k, 3], dark, { alpha });
      // a bracket from each slider up to the underside of the cushion
      const yR = hip[0] + 10, yF = sy + D / 2 - 50, under = y => hip[1] + (y - hip[0]) * Math.tan(p) - th / Math.cos(p) - 2;
      for (const sg of [-1, 1]) {
        const x = cx + sg * W * 0.28;
        this.prismX(X, [[yR, zb], [yF, zb], [yF, under(yF)], [yR, under(yR)]], x - 3, x + 3, shade(pal.metal, 1.1), { alpha });
      }
    }

    sceneSfx4(P, shown) {
      const s = this.sfx, pal = this.pal, act = P.act || [s.cfg.center, s.cfg.center, s.cfg.center, s.cfg.center];
      const center = s.cfg.center;
      const X = M.transform({ heave: shown.heave, pitch: shown.pitch, roll: shown.roll }, this.pivot);
      const N = M.transform({}, this.pivot);
      // neutral ghost of the frame
      const f = s.frame;
      const ghost = [[f.x0, f.y0, f.z], [f.x1, f.y0, f.z], [f.x1, f.y1, f.z], [f.x0, f.y1, f.z]];
      for (let i = 0; i < 4; i++) this.line(N.at(ghost[i]), N.at(ghost[(i + 1) % 4]), [...pal.mut, 0.35], 1, [5, 5]);
      this.upper3d(X, pal);
      this.drawCom(X);
      for (const foot of s.feet) {                                   // mount plate: actuator to rail
        const sgn = foot[0] < (f.x0 + f.x1) / 2 ? 1 : -1;
        this.boxX(X, [foot[0] + sgn * 52, foot[1], f.z + 40], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [4, 72, 58], shade(pal.metal, 1.15));
      }
      const names = ["FL", "FR", "RL", "RR"], fb = this.frame.feedback, I = [1, 0, 0], Y = [0, 1, 0], Z = [0, 0, 1];
      const down = X.dir([0, 0, -1]), upF = X.dir(Z);
      this.joints = [];                                                                 // for checks: where each actuator meets the frame
      s.feet.forEach((foot, i) => {
        // The casing is bolted to the frame, so it moves with the frame (same transform, no pivot between them).
        // The rod comes out of its lower end along the casing's axis and stands on a foot on the floor.
        const exit0 = [foot[0], foot[1], 30 + center];                                  // rod exit at neutral, frame space
        const cb = X.at(exit0), reach = (cb[2] - 12) / Math.max(0.2, -down[2]), tip = M.add(cb, M.scl(down, reach));
        const sgn = foot[0] < (f.x0 + f.x1) / 2 ? 1 : -1;
        this.joints.push({ exit: cb, plate: X.at([foot[0] + sgn * 52, foot[1], f.z + 40]), tip });
        this.box([tip[0], tip[1], 6], [I, Y, Z], [45, 45, 6], pal.frame);                // floor foot
        this.tube(tip, cb, 15, pal.chrome, { square: true });                            // moving rod
        this.boxX(X, M.add(exit0, [0, 0, s.casing / 2]), [I, Y, Z], [48, 48, s.casing / 2], pal.metal);   // 100x100 profile
        if (s.motorTop) this.boxX(X, M.add(exit0, [0, 0, s.casing + 70]), [I, Y, Z], [40, 40, 70], shade(pal.metal, 0.75));
        if (fb && Number.isFinite(fb[i])) {                                             // reported position: where the casing's end would be
          const off = (fb[i] - act[i]) * this.mag;
          this.ring(M.add(cb, M.scl(upF, off)), upF, 30, 3, pal.ok);
        }
        if (this.labels) this.text(X.at(M.add(exit0, [0, 0, s.casing + (s.motorTop ? 160 : 20)])), `${names[i]} ${act[i].toFixed(1)}`, pal.text, { mono: true, center: true });
      });
    }

    sceneHex(P, shown) {
      const pal = this.pal, X = M.transform(shown, this.pivot), N = M.transform({}, this.pivot);
      // base plate through the motor positions
      const base = this.legs.map(L => [L.pv[0], L.pv[1], 4]);
      const ctr = base.reduce((s, p) => M.add(s, M.scl(p, 1 / base.length)), [0, 0, 0]);
      base.sort((a, b) => Math.atan2(a[0] - ctr[0], a[1] - ctr[1]) - Math.atan2(b[0] - ctr[0], b[1] - ctr[1]));
      this.face(base, pal.frame, { edge: [...pal.grid, 0.9] });
      // neutral ghost of the top ring
      const ring0 = this.topRing.map(i => N.at(this.legs[i].up));
      for (let i = 0; i < ring0.length; i++) this.line(ring0[i], ring0[(i + 1) % ring0.length], [...pal.mut, 0.35], 1, [5, 5]);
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
          const k = this.ps, motorC = M.sub(L.pv, M.scl(L.ax, 70 * k)), side = M.norm(M.cross(L.ax, [0, 0, 1]));
          this.box(motorC, [L.ax, side, [0, 0, 1]], [70 * k, 45 * k, 45 * k], pal.metal);
          this.tube([L.pv[0], L.pv[1], 0], [L.pv[0], L.pv[1], Math.max(0, L.pv[2] - 50 * k)], 14 * k, pal.frame);
          this.tube(hub, s.foot, 13 * k, mix(pal.metal, pal.acc, 0.55));                      // crank arm
          this.ball(hub, 16 * k, pal.metal);
          this.tube(s.foot, T, Math.max(2, 7 * k), s.reach ? mix(pal.chrome, pal.acc2, 0.35) : pal.warn);  // rod
          this.ball(s.foot, 12 * k, pal.chrome); this.ball(T, 12 * k, pal.chrome);
        } else {
          const len = M.len(M.sub(T, L.base)), dir = M.norm(M.sub(T, L.base));
          const sleeveEnd = M.add(L.base, M.scl(dir, L.mid * 0.55));
          const k = this.ps;
          this.tube(L.base, sleeveEnd, 26 * k, pal.metal);
          this.tube(sleeveEnd, T, 14 * k, pal.chrome);
          this.ball(L.base, 16 * k, pal.metal); this.ball(T, 12 * k, pal.chrome);
          if (this.labels) this.text(M.scl(M.add(L.base, T), 0.5), `${i + 1} ${(len - L.mid >= 0 ? "+" : "")}${(len - L.mid).toFixed(0)}`, pal.mut, { mono: true, small: true });
        }
        if (this.labels && L.rotary) this.text(L.pv, String(i + 1), pal.mut, { mono: true, small: true, dy: 18 });
      });
      // the top platform: profile between neighbouring top joints, a plate, posts up to the cockpit frame
      const ring = this.topRing.map(i => tops[i]), top0 = this.topRing.map(i => this.legs[i].up);
      this.face(ring, mix(pal.frame, pal.metal, 0.4), { alpha: 0.6, edge: [...mix(pal.metal, pal.text, 0.35), 0.5], lw: 1 });
      const bw = 40 * Math.min(1, this.ps);
      for (let i = 0; i < top0.length; i++) this.beamX(X, top0[i], top0[(i + 1) % top0.length], bw, bw, pal.frame, { edgeA: 0.3 });
      if (this.outline) this.face(this.outline.map(p => X.at(p)), pal.metal, { alpha: 0.1, edge: [...mix(pal.metal, pal.text, 0.3), 0.45] });
      if (this.cockpit && !(this.model && this.model.extrusion))
        for (const [x, y] of this.posts || []) this.beamX(X, [x, y, this.pivot[2] + 20], [x, y, this.cockpitBox.z], 40, 40, pal.frame);
      this.upper3d(X, pal);
      this.drawCom(X);
      this.reach = { worst, out };
    }

    /* the positive direction of one axis, drawn at the platform */
    axisHint(axis, shown) {
      const X = M.transform(shown, this.pivot), c = X.at(this.pivot), R = Math.min(260, this.radius * 0.32), col = this.pal.acc2;
      const words = { surge: "+ surge: forward", sway: "+ sway: right", heave: "+ heave: up", pitch: "+ pitch: front up",
        roll: "+ roll: right side up", yaw: "+ yaw: nose right" };
      const arrow = pts => {
        for (let i = 0; i + 1 < pts.length; i++) this.tube(pts[i], pts[i + 1], 6, col, { over: true, round: true });
        const a = pts[pts.length - 2], b = pts[pts.length - 1], d = M.norm(M.sub(b, a));
        const side = M.norm(M.len(M.cross(d, this.basis.fwd)) > 1e-6 ? M.cross(d, this.basis.fwd) : [1, 0, 0]);
        for (const s of [-1, 1]) this.tube(b, M.add(b, M.add(M.scl(d, -R * 0.16), M.scl(side, s * R * 0.09))), 6, col, { over: true, round: true });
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
        t.A = this.proj(t.p);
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

  RigView.gpu = () => ({ webgl: GPU.ok(), soft: GPU.soft });
  window.RigView = RigView;
})();
