"use strict";
/* Shows the 3D model in plain WebGL 2, no libraries. The shapes and files come from mesh-worker.js.
   Ridges and points are a texture: every corner of the mesh knows its spot on the print, so the
   lines bend with the flat triangles and cannot float above them, whatever the detail level. */
(() => {
  const box = $("#three"), cv = $("#th-canvas"), HOME = [.1, .38], SIZE = 10;
  let gl = null, prog, u = {}, bufs = {}, tex = null, htex = null, mesh = null, art = null, rot = [...HOME], zoom = 1, raf = 0, last = 0, spinDrag = null, showing = null;

  /* ---- the print as a picture: ridges in red, points in green */
  function readPrint() {
    const im = st.img.skeleton, o = el("canvas"), w = o.width = im.width, h = o.height = im.height, c = o.getContext("2d", { willReadFrequently: true }); c.drawImage(im, 0, 0);
    const px = c.getImageData(0, 0, w, h).data, dark = (x, y) => px[(y * w + x) * 4] < 128, on = new Uint8Array(w * h), spot = new Map(), box = [w, h, 0, 0];
    for (let y = 0; y < h - 1; y++) for (let x = 0; x < w - 1; x++) if (dark(x, y) && dark(x + 1, y) && dark(x, y + 1) && dark(x + 1, y + 1)) { on[y * w + x] = 1; spot.set(y * w + x, [x + 1, y + 1]); box[0] = Math.min(box[0], x); box[1] = Math.min(box[1], y); box[2] = Math.max(box[2], x); box[3] = Math.max(box[3], y); }   /* the picture shows lines 2 px wide */
    const at = (x, y) => x >= 0 && x < w && y >= 0 && y < h && on[y * w + x];
    /* even out the pixel steps by averaging each spot with its neighbors, three times */
    for (let k = 0; k < 3; k++) { const next = new Map(); for (const id of spot.keys()) { const x = id % w, y = (id - x) / w; let X = 0, Y = 0, n = 0; for (let j = -1; j < 2; j++) for (let i = -1; i < 2; i++) if (at(x + i, y + j)) { const q = spot.get((y + j) * w + x + i); X += q[0]; Y += q[1]; n++; } next.set(id, n > 2 ? [X / n, Y / n] : spot.get(id)); } for (const [id, q] of next) spot.set(id, q); }
    const path = new Path2D(), line = (p, x, y) => { const q = spot.get(y * w + x); path.moveTo(...p); path.lineTo(...q); };
    for (const [id, p] of spot) { const x = id % w, y = (id - x) / w, r = at(x + 1, y), d = at(x, y + 1); if (r) line(p, x + 1, y); if (d) line(p, x, y + 1); if (!r && !d && at(x + 1, y + 1)) line(p, x + 1, y + 1); if (!d && !at(x - 1, y) && at(x - 1, y + 1)) line(p, x - 1, y + 1); }
    return { w, h, path, box: spot.size ? box : [0, 0, w, h], pts: readPoints() };
  }
  const readPoints = () => visible().map(m => [m.view.x + .5, m.view.y + .5]);
  function drawPrint(c, ridge, dot) {
    c.lineCap = c.lineJoin = "round"; c.lineWidth = 3.7;
    if (ridge) { c.strokeStyle = ridge; c.stroke(art.path); }
    if (dot) { c.fillStyle = dot; for (const [x, y] of art.pts) { c.beginPath(); c.arc(x, y, 4.6, 0, 7); c.fill(); } }
  }

  function upload() {
    const z = Math.min(5, Math.min(4096, gl.getParameter(gl.MAX_TEXTURE_SIZE)) / Math.max(art.w, art.h)), o = el("canvas"), c = o.getContext("2d"); o.width = Math.round(art.w * z); o.height = Math.round(art.h * z);
    c.fillStyle = "#000"; c.fillRect(0, 0, o.width, o.height); c.scale(o.width / art.w, o.height / art.h); drawPrint(c, "#f00"); c.globalCompositeOperation = "lighter"; drawPrint(c, null, "#0f0");
    tex = tex || gl.createTexture(); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4); gl.bindTexture(gl.TEXTURE_2D, tex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, o); gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    const x = gl.getExtension("EXT_texture_filter_anisotropic"); if (x) gl.texParameterf(gl.TEXTURE_2D, x.TEXTURE_MAX_ANISOTROPY_EXT, Math.min(8, gl.getParameter(x.MAX_TEXTURE_MAX_ANISOTROPY_EXT)));
  }
  /* the height map, with hand-made smaller copies because browsers cannot make them for this format */
  function uploadHeight(shape) {
    if (showing === shape) return; showing = shape; let { W, H } = art.height, data = art.height[shape]; htex = htex || gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, htex);
    for (let level = 0; ; level++) { gl.texImage2D(gl.TEXTURE_2D, level, gl.R16F, W, H, 0, gl.RED, gl.FLOAT, data); if (W === 1 && H === 1) break; const w = Math.max(1, W >> 1), h = Math.max(1, H >> 1), b = new Float32Array(w * h); for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const X = Math.min(W - 1, 2 * x + 1), Y = Math.min(H - 1, 2 * y + 1); b[y * w + x] = (data[2 * y * W + 2 * x] + data[2 * y * W + X] + data[Y * W + 2 * x] + data[Y * W + X]) / 4; } W = w; H = h; data = b; }
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  }

  /* ---- drawing */
  function start() {
    gl = cv.getContext("webgl2", { alpha: false, antialias: true, preserveDrawingBuffer: true }); if (!gl) return false;
    const sh = (t, s) => { const o = gl.createShader(t); gl.shaderSource(o, s); gl.compileShader(o); return o; };
    prog = gl.createProgram();
    gl.attachShader(prog, sh(gl.VERTEX_SHADER, `#version 300 es
      layout(location=0) in vec3 p; layout(location=1) in vec2 uv; layout(location=2) in vec2 sa; layout(location=3) in vec3 nm; uniform vec2 r; uniform vec2 k; out highp vec3 q; out highp vec3 N; out highp vec2 t; out highp vec2 n;
      void main(){ float a=cos(r.y),b=sin(r.y),c=cos(r.x),d=sin(r.x); q=vec3(a*p.x+b*p.z,p.y,-b*p.x+a*p.z); q=vec3(q.x,c*q.y-d*q.z,d*q.y+c*q.z); N=vec3(a*nm.x+b*nm.z,nm.y,-b*nm.x+a*nm.z); N=vec3(N.x,c*N.y-d*N.z,d*N.y+c*N.z); t=uv; n=sa; float w=8.0-q.z; gl_Position=vec4(q.xy*k*8.0,(w-8.0)*0.12*w,w); }`));
    gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, `#version 300 es
      precision highp float; in highp vec3 q; in highp vec3 N; in highp vec2 t; in highp vec2 n; uniform int mode; uniform vec3 bg,bar,ink; uniform vec2 show; uniform float shade,line,raise; uniform bool even; uniform sampler2D art; uniform sampler2D high; out vec4 o;
      void main(){
        vec2 a=texture(art,t).rg*show*step(0.0,t.x)*step(t.x,1.0)*step(0.0,t.y)*step(t.y,1.0);
        if(mode==1){ o=vec4(bar,line*clamp(.7+q.z*.4,.2,1.0)*(1.0-.9*max(a.r,a.g))); return; }   /* mesh lines pass under the ridges */
        vec3 f=normalize(cross(dFdx(q),dFdy(q))); if(f.z<0.0) f=-f;
        if(even){ f=normalize(N);
          if(raise>0.0 && t.x>0.0 && t.x<1.0 && t.y>0.0 && t.y<1.0){                       /* slope of the ridges, at the sharpness this zoom level needs */
            vec3 X=dFdx(q), Y=dFdy(q), A=cross(Y,f), B=cross(f,X); float D=dot(X,A), h=texture(high,t).r;
            vec3 g=sign(D)*((texture(high,t+dFdx(t)).r-h)*A+(texture(high,t+dFdy(t)).r-h)*B)*raise; f=normalize(abs(D)*f-g); } }
        float lit=raise>0.0?.5+.5*dot(f,normalize(vec3(-.75,.8,.65))):clamp(dot(f,normalize(vec3(-.45,.55,.8))),0.0,1.0), e=pow(abs((n.x-1.0)/.74),3.2)+pow(n.y/.92,3.2), w=max(fwidth(e),.0001);
        float nail=1.0-smoothstep(1.0-w,1.0+w,e), rim=1.0-smoothstep(w*.8,w*1.8,abs(e-1.0));
        float tone=dot(bar-bg,vec3(1.0))>0.0?lit:1.0-lit;                /* on a dark page the lit side is the brighter one */
        vec3 c=mix(bg,bar,shade*clamp(.05+(raise>0.0?(tone==lit?.95:1.35):.45)*tone,0.0,1.0));
        c=mix(c,bg,nail*shade*.45); c=mix(c,bar,rim*.9); c=mix(c,ink,a.r*(raise>0.0&&shade>0.0?.16:.88)); c=mix(c,vec3(.85,.29,.1),a.g);
        o=vec4(c,mode==2?max(max(a.r,a.g),rim):1.0);
        if(o.a<.02) discard;
      }`));
    gl.linkProgram(prog); if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { console.error(gl.getProgramInfoLog(prog)); gl = null; return false; }
    for (const n of ["r", "k", "mode", "bg", "bar", "ink", "show", "shade", "line", "raise", "even", "art", "high"]) u[n] = gl.getUniformLocation(prog, n); return true;
  }
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const rgb = n => { const h = css(n).replace("#", ""), f = h.length === 3 ? [...h].map(c => c + c).join("") : h; return [0, 2, 4].map(i => parseInt(f.slice(i, i + 2), 16) / 255); };
  function paint3() {
    if (!gl || !mesh || box.hidden) return; const d = Math.min(2, devicePixelRatio || 1), w = Math.round(cv.clientWidth * d), h = Math.round(cv.clientHeight * d); if (!w || !h) return; if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
    const bg = rgb("--panel"), k = .45 * zoom, solid = $("#th-solid").checked, ridges = $("#th-ridges").checked, lv = mesh.options.detail;
    gl.viewport(0, 0, w, h); gl.clearColor(...bg, 1); gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT); gl.useProgram(prog); gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.bindBuffer(gl.ARRAY_BUFFER, bufs.v); [[3, 0], [2, 12], [2, 20], [3, 28]].forEach(([n, at], i) => { gl.enableVertexAttribArray(i); gl.vertexAttribPointer(i, n, gl.FLOAT, false, SIZE * 4, at); });
    gl.uniform2f(u.r, ...rot); gl.uniform2f(u.k, k * Math.min(1, h / w), k * Math.min(1, w / h)); gl.uniform3f(u.bg, ...bg); gl.uniform3f(u.bar, ...rgb("--bar")); gl.uniform3f(u.ink, ...rgb("--ink"));
    gl.uniform2f(u.show, +ridges, +$("#th-points").checked); gl.uniform1f(u.shade, solid && $("#th-shade").checked ? 1 : 0); gl.uniform1f(u.line, (mesh.relief && solid && $("#th-shade").checked ? .4 : 1) * (ridges ? [.95, .55, .3, .14] : [1, .85, .6, .35])[lv] * (mesh.options.shape === "plaque" ? .5 : 1));
    gl.uniform1i(u.art, 0); gl.uniform1i(u.high, 1); gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, htex); gl.activeTexture(gl.TEXTURE0); gl.uniform1i(u.even, +(lv > 1)); gl.uniform1f(u.raise, mesh.raise);
    const faces = m => { gl.uniform1i(u.mode, m); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, bufs.tri); gl.drawElements(gl.TRIANGLES, mesh.tri.length, gl.UNSIGNED_INT, 0); };
    const lines = () => { gl.uniform1i(u.mode, 1); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, bufs.edge); gl.drawElements(gl.LINES, mesh.edge.length, gl.UNSIGNED_INT, 0); };
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    if (solid) { gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 1); faces(0); gl.disable(gl.POLYGON_OFFSET_FILL); gl.enable(gl.BLEND); lines(); }
    else { gl.enable(gl.BLEND); gl.disable(gl.DEPTH_TEST); lines(); faces(2); }
    gl.disable(gl.BLEND);
    $("#th-shade").disabled = !solid;
  }

  /* ---- the worker: one question at a time, and only the newest settings count */
  let worker = null, count = 0; const asked = new Map();
  function ask(q, move = []) {
    if (!worker) { worker = new Worker("/static/mesh-worker.js"); worker.onmessage = ({ data }) => { const p = asked.get(data.id); asked.delete(data.id); data.error ? p?.no(new Error(data.error)) : p?.ok(data); }; worker.onerror = e => { for (const p of asked.values()) p.no(new Error(e.message || "The 3D builder stopped.")); asked.clear(); worker = null; art = null; }; }
    return new Promise((ok, no) => { const id = ++count; asked.set(id, { ok, no }); worker.postMessage({ ...q, id }, move); });
  }
  const say = t => $("#th-busy").textContent = t, READY = "Drag to turn, scroll to zoom";
  const number = (sel, lo, hi, none) => { const i = $(sel), v = parseFloat(i.value.replace(",", ".")); return Math.max(lo, Math.min(hi, Number.isFinite(v) ? v : none)); };
  const val = k => $("#th-" + k).value;
  function options() {
    const plaque = val("shape") === "plaque"; for (const o of $("#th-detail").options) o.disabled = plaque && +o.value < 2; if (plaque && +val("detail") < 2) $("#th-detail").value = "2";
    $("#th-widthname").textContent = plaque ? "Plaque width, mm" : "Finger width, mm"; $("#th-wallname").textContent = plaque ? "Thickness, mm" : "Wall, mm"; $("#th-bodyrow").hidden = plaque; $("#th-wallrow").hidden = !plaque && val("body") === "solid"; $("#th-relief").disabled = +val("detail") < 2; $("#th-relief").title = $("#th-relief").disabled ? "Needs High or Very high detail" : "";
    const width = number("#th-width", 10, 150, 17); $("#th-width").value = width;
    return { shape: val("shape"), detail: +val("detail"), body: val("body"), wall: number("#th-wall", .4, 20, 1.6), width, relief: +val("relief"), mirror: val("mirror") === "mirror" };
  }
  let making = false, again = false;
  async function redo() {
    if (!art || box.hidden) return; if (making) { again = true; return; } making = true; $("#th-save").disabled = true; const mine = art;
    try {
      do { again = false; const o = options(), late = setTimeout(() => say("Building the model…"), 150); let r; try { r = await ask({ build: o }); } finally { clearTimeout(late); }
        if (art !== mine) break; mesh = r.model; uploadHeight(o.shape);
        for (const [k, t] of [["v", gl.ARRAY_BUFFER], ["tri", gl.ELEMENT_ARRAY_BUFFER], ["edge", gl.ELEMENT_ARRAY_BUFFER]]) { bufs[k] = bufs[k] || gl.createBuffer(); gl.bindBuffer(t, bufs[k]); gl.bufferData(t, mesh[k], gl.STATIC_DRAW); }
        facts(); paint3(); } while (again);
      say(READY);
    } catch (e) { say("The model could not be built. " + e.message); }
    finally { making = false; $("#th-save").disabled = !mesh; if (art !== mine) redo(); }
  }
  const mm = v => `${v < 1 ? v.toFixed(2) : v < 10 ? v.toFixed(1) : Math.round(v)} mm`;
  function facts() {
    const f = mesh.facts, o = mesh.options, real = o.mirror === !st.report.finger?.photo, wall = f.wall === null ? null : Math.round(f.wall * 100) / 100;
    if (wall !== null && !again && Math.abs(wall - o.wall) > .01 && document.activeElement !== $("#th-wall")) $("#th-wall").value = wall;      /* never overwrite a newer choice */
    rows("#th-facts", [["Size", f.size.map(x => x < 10 ? x.toFixed(1) : Math.round(x)).join(" × ") + " mm"], ["Material", `${f.cm3 < 10 ? f.cm3.toFixed(1) : Math.round(f.cm3)} cm³` + (f.saved ? `, ${Math.round(f.saved * 100)}% less than solid` : "")], ["Ridges", `${mm(f.spacing)} apart, ` + (f.height ? `${mm(f.height)} high` : "not raised")], ["Triangles", f.triangles.toLocaleString()]]);
    $("#th-way").textContent = o.shape === "plaque" ? (o.mirror ? "Pressed on paper, it leaves a print like your image." : "It looks like your image.") : (o.mirror ? "Mirrored compared with your image" : "It looks like your image") + (real ? ", which is how the ridges lie on the real finger." : ". On the real finger the ridges lie the other way around.");
    /* rule of thumb: one line of the nozzle for a ridge and one for a valley */
    const c = $("#th-check"), kind = val("preset"), need = kind === "fdm" ? .8 : .2, wide = Math.ceil(o.width * need / f.spacing), low = kind === "fdm" ? .2 : .05; c.hidden = kind === "look"; c.className = "msg";
    if (kind !== "look") { const bad = f.spacing < need ? `Too fine for a ${kind === "fdm" ? "0.4 mm nozzle" : "typical resin printer"}: the ridges need to be at least ${need} mm apart. Make the model at least ${wide} mm wide.` : !f.height ? "The ridges are not raised. Choose High or Very high detail and a relief." : f.height < low ? `The ridges are only ${mm(f.height)} high, which may not show. Choose more relief.` : ""; if (bad) c.classList.add("error"); c.textContent = bad || `Should print on a ${kind === "fdm" ? "0.4 mm nozzle" : "typical resin printer"}. ` + (o.shape === "plaque" ? "Print it lying on its back." : "It stands on its base. Check the slicer preview for supports" + (o.body === "hollow" ? " inside the tip." : ".")); }
  }

  const PRESETS = { look: { width: [17, 60], wall: 1.6, relief: 1, detail: 1 }, resin: { width: [17, 25], wall: 2, relief: 1, detail: 3 }, fdm: { width: [40, 80], wall: 1.6, relief: 3, detail: 2 } };
  const preset = all => { const p = PRESETS[val("preset")], plaque = val("shape") === "plaque"; $("#th-width").value = p.width[+plaque]; $("#th-wall").value = plaque ? 2 : p.wall; if (all) { $("#th-relief").value = p.relief; $("#th-detail").value = p.detail; } redo(); };
  $("#th-preset").onchange = () => preset(true); $("#th-shape").onchange = () => { rot = [...HOME]; preset(false); }; ["detail", "relief", "body", "wall", "width", "mirror"].forEach(k => $("#th-" + k).onchange = redo);

  async function open() {
    if (!st.report || box.hidden) return; if (!gl && !start()) return say("This browser cannot show 3D graphics (WebGL 2 is off).");
    if (art && art.from === st.img) { art.pts = readPoints(); upload(); if (art.height) { mesh?.options ? (facts(), paint3()) : redo(); } spin(); return; }
    const mine = art = { ...readPrint(), from: st.img }; mesh = null; showing = null; $("#th-save").disabled = true; say("Reading the ridges…"); gl.clearColor(...rgb("--panel"), 1); gl.clear(gl.COLOR_BUFFER_BIT); upload();
    const im = st.img.enhanced, o = el("canvas"), c = o.getContext("2d", { willReadFrequently: true }); o.width = im.width; o.height = im.height; c.drawImage(im, 0, 0); const q = c.getImageData(0, 0, o.width, o.height).data, px = new Uint8Array(o.width * o.height); for (let i = 0; i < px.length; i++) px[i] = q[i * 4];
    try { const r = await ask({ art: { px, w: o.width, h: o.height, box: mine.box } }, [px.buffer]); if (art !== mine) return; mine.height = r.art; await redo(); spin(); } catch (e) { say("The ridges could not be read. " + e.message); }
  }
  document.addEventListener("panel", open); document.addEventListener("newprint", open);

  function tick(t) { if (box.hidden || !$("#th-spin").checked) { raf = 0; return; } rot[1] += Math.min(50, t - last) * .0006; last = t; paint3(); raf = requestAnimationFrame(tick); }
  const spin = () => { if (!raf && $("#th-spin").checked) { last = performance.now(); raf = requestAnimationFrame(tick); } };
  const zoomBy = k => { zoom = Math.max(.6, Math.min(8, zoom * k)); paint3(); };
  ["th-ridges", "th-points", "th-solid", "th-shade"].forEach(k => $("#" + k).onchange = paint3); $("#th-spin").onchange = spin;
  $("#th-in").onclick = () => zoomBy(1.25); $("#th-out").onclick = () => zoomBy(.8); $("#th-reset").onclick = () => { rot = [...HOME]; zoom = 1; paint3(); };
  cv.onkeydown = e => { const m = { ArrowLeft: [0, -.12], ArrowRight: [0, .12], ArrowUp: [-.12, 0], ArrowDown: [.12, 0] }[e.key]; if (m) { e.preventDefault(); rot = [Math.max(-1.5, Math.min(1.5, rot[0] + m[0])), rot[1] + m[1]]; paint3(); } else if (e.key === "+" || e.key === "=") zoomBy(1.2); else if (e.key === "-") zoomBy(.83); };
  cv.onpointerdown = e => { spinDrag = [e.clientX, e.clientY]; cv.setPointerCapture(e.pointerId); $("#th-spin").checked = false; };
  cv.onpointermove = e => { if (!spinDrag) return; rot = [Math.max(-1.5, Math.min(1.5, rot[0] + (e.clientY - spinDrag[1]) * .008)), rot[1] + (e.clientX - spinDrag[0]) * .008]; spinDrag = [e.clientX, e.clientY]; paint3(); };
  cv.onpointerup = cv.onpointercancel = () => spinDrag = null; cv.addEventListener("wheel", e => { e.preventDefault(); zoomBy(Math.exp(-e.deltaY / 600)); }, { passive: false });
  new ResizeObserver(paint3).observe(cv); document.addEventListener("themechange", paint3);
  $("#th-png").onclick = () => { if (!mesh) return; paint3(); cv.toBlob(b => save(b, "3d.png")); };

  /* ---- files */
  async function texture() {                                          /* covers the whole model, so it works in any program */
    const [x0, y0, x1, y1] = mesh.uv, W = (x1 - x0) * art.w, H = (y1 - y0) * art.h, z = Math.min(5, 4096 / Math.max(W, H)), o = el("canvas"), c = o.getContext("2d"); o.width = Math.round(W * z); o.height = Math.round(H * z);
    c.fillStyle = "#e9eef2"; c.fillRect(0, 0, o.width, o.height); c.scale(z, z); c.translate(-x0 * art.w, -y0 * art.h); drawPrint(c, $("#th-ridges").checked && "#1c2a35", $("#th-points").checked && "#d94a1a");
    return new Uint8Array(await (await new Promise(r => o.toBlob(r))).arrayBuffer());
  }
  $("#th-save").onclick = async e => {
    const b = e.currentTarget, name = b.textContent, kind = val("format"); if (b.disabled) return; b.disabled = true; b.textContent = "Preparing…";
    try { const r = await ask({ file: kind, png: kind === "obj" ? await texture() : null }); save(new Blob([r.file], { type: { "3mf": "model/3mf", stl: "model/stl", obj: "application/zip" }[kind] }), kind === "obj" ? "3d.zip" : kind); } catch (x) { say("The file could not be made. " + x.message); }
    finally { b.disabled = false; b.textContent = name; }
  };
})();
