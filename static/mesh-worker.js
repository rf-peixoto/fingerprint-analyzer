"use strict";
/* Builds the 3D models and their files. Runs in a background worker so that the page stays responsive.
   Lengths are in half model widths until a file is written; files are in millimeters.
   The finger is a generic shape. Fine triangles are used only where the print has ridges.
   Height: 102 ± 26 µm at 458 µm spacing in 26 people, quoted by Dzidek et al., J. R. Soc. Interface 2017. */
const GRIDS = [[12, 8], [28, 20], [64, 46], [140, 104]], LEN = 3.75, VIEW_SPACING = 9, HZ = 4;      /* ridges are 9 px apart in the results image */
const LIFE = 17, REAL_SPACING = .48, REAL_HEIGHT = .1;                                                   /* mm: width of a typical fingertip, ridge spacing, valley to top */
const RIDGE = REAL_SPACING / (LIFE / 2), FINE = [0, 0, 5, 7.3], SIZE = 10;                               /* triangles per ridge; numbers per corner: place 3, spot on the print 2, spot on the finger 2, direction 3 */

/* ---- shape: s runs from the tip (0) to the base (LEN), a goes around with 0 at the pad and ±π at the nail */
const bump = (s, at, wide) => Math.exp(-(((s - at) / wide) ** 2)), dome = (s, n, p) => { const t = Math.min(1, s / n); return Math.pow(1 - Math.pow(1 - t, p), 1 / p); };
const half = s => dome(s, 1.45, 2.15) * (1 - .07 * bump(s, 2.45, .6) + .02 * bump(s, 3.2, .4));
const pad = s => dome(s, 1.3, 2.1) * (.7 + .17 * bump(s, 1.35, .85) + .05 * bump(s, 3.7, .5)) - .035 * bump(s, 2.95, .09);   /* the soft pad, then the crease of the joint */
const inside = s => pad(s) + .035 * bump(s, 2.95, .09) - .035 * bump(s, 2.95, .4);                                       /* the pad without the sharp crease, for the inner wall */
const top = s => dome(s, .95, 2.2) * (.6 + .07 * bump(s, 3.1, .5));
const nailAt = (s, d) => Math.pow(Math.abs((s - 1) / .74), 3.2) + Math.pow(Math.abs(d) / .92, 3.2);                /* below 1 is nail */
function point(s, a, fine, front = pad) {
  const c = Math.cos(a), n = fine && c < 0 ? .035 * Math.max(0, Math.min(1, (1.12 - nailAt(s, Math.PI - Math.abs(a))) * 5)) : 0;
  return [half(s) * Math.sin(a), LEN / 2 - s, c >= 0 ? front(s) * c : -(top(s) + n) * Math.pow(-c, .85)];
}
/* distance walked along the middle of the pad from the tip */
const STEPS = 600, walk = [0]; for (let i = 1; i <= STEPS; i++) { const a = (i - 1) / STEPS * LEN, b = i / STEPS * LEN; walk.push(walk[i - 1] + Math.hypot(b - a, pad(b) - pad(a))); }
const along = s => { const i = Math.min(STEPS - 1, Math.floor(s / LEN * STEPS)); return walk[i] + (walk[i + 1] - walk[i]) * (s / LEN * STEPS - i); };
const atWalk = d => { let i = 1; while (i < STEPS && walk[i] < d) i++; return (i - 1 + (d - walk[i - 1]) / (walk[i] - walk[i - 1])) / STEPS * LEN; };
function normal(s, a, fine, front) {
  const e = .004, p = point(Math.max(0, s - e), a, fine, front), q = point(Math.min(LEN, s + e), a, fine, front), l = point(s, a - e, fine, front), g = point(s, a + e, fine, front), S = q.map((v, i) => v - p[i]), A = g.map((v, i) => v - l[i]);
  const n = [S[1] * A[2] - S[2] * A[1], S[2] * A[0] - S[0] * A[2], S[0] * A[1] - S[1] * A[0]], m = Math.hypot(...n); return s < 1e-6 || m < 1e-12 ? [0, 1, 0] : n.map(v => v / m);
}
/* volume of a closed mesh and of the solid finger, in cubic half widths */
const volume = (v, tri) => { let t = 0; for (let i = 0; i < tri.length; i += 3) { const [a, b, c] = [tri[i] * SIZE, tri[i + 1] * SIZE, tri[i + 2] * SIZE]; t += v[a] * (v[b + 1] * v[c + 2] - v[b + 2] * v[c + 1]) + v[a + 1] * (v[b + 2] * v[c] - v[b] * v[c + 2]) + v[a + 2] * (v[b] * v[c + 1] - v[b + 1] * v[c]); } return Math.abs(t) / 6; };
const SOLID = (() => { let t = 0; const N = 300, M = 120; for (let i = 0; i < N; i++) { const s = (i + .5) / N * LEN; for (let j = 0; j < M; j++) { const p = point(s, j / M * 2 * Math.PI, false), q = point(s, (j + 1) / M * 2 * Math.PI, false); t += Math.abs(p[2] * q[0] - p[0] * q[2]) / 2 * LEN / N; } } return t; })();

/* ---- height of the skin, 1 on top of a ridge and 0 in a valley, from the cleaned picture (dark = ridge).
   Around the print the finger is level with the tops and the plaque with the valleys. */
function readHeight(px, w, h) {
  const blur = (a, R) => { for (const [n, m, dn, dm] of [[h, w, w, 1], [w, h, 1, w]]) { const b = new Float32Array(a.length); for (let i = 0; i < n; i++) { let t = 0; const g = k => a[i * dn + Math.max(0, Math.min(m - 1, k)) * dm]; for (let k = -R; k <= R; k++) t += g(k); for (let k = 0; k < m; k++) { b[i * dn + k * dm] = t / (2 * R + 1); t += g(k + R + 1) - g(k - R); } } a = b; } return a; };
  let used = new Float32Array(w * h); for (let i = 0; i < w * h; i++) used[i] = px[i] < 250 ? 1 : 0;
  used = blur(used, 5).map(v => v > .35 ? 1 : 0); used = blur(blur(used, 5), 4).map(v => Math.max(0, v * 2 - 1));        /* fades out inside the edge of the print */
  const a = new Float32Array(w * h); for (let i = 0; i < w * h; i++) a[i] = 1 - Math.pow(px[i] / 255, 1.5) * used[i];        /* round tops, narrower valleys */
  /* enlarge with a smooth curve so that no pixel steps show */
  const W = w * HZ, H = h * HZ, B = Array.from({ length: HZ }, (_, i) => { const t = (i + .5) / HZ + (i + .5 < HZ / 2 ? .5 : -.5), u = 1 - t; return [u * u * u / 6, (3 * t * t * t - 6 * t * t + 4) / 6, (3 * u * u * u - 6 * u * u + 4) / 6, t * t * t / 6]; });
  const mid = new Float32Array(W * h), out = new Float32Array(W * H), first = x => Math.floor((x + .5) / HZ - .5) - 1, cl = (v, n) => Math.max(0, Math.min(n - 1, v));
  for (let X = 0; X < W; X++) { const f = first(X), b = B[X % HZ], q = [0, 1, 2, 3].map(k => cl(f + k, w)); for (let y = 0; y < h; y++) mid[y * W + X] = b[0] * a[y * w + q[0]] + b[1] * a[y * w + q[1]] + b[2] * a[y * w + q[2]] + b[3] * a[y * w + q[3]]; }
  for (let Y = 0; Y < H; Y++) { const f = first(Y), b = B[Y % HZ], q = [0, 1, 2, 3].map(k => cl(f + k, h) * W); for (let X = 0; X < W; X++) out[Y * W + X] = b[0] * mid[q[0] + X] + b[1] * mid[q[1] + X] + b[2] * mid[q[2] + X] + b[3] * mid[q[3] + X]; }
  let lo = 1; for (const v of out) if (v < lo) lo = v; if (lo < 1) for (let i = 0; i < out.length; i++) out[i] = Math.min(1, (out[i] - lo) / (1 - lo));
  /* a typical valley should reach the full depth, so measure how deep they are, spot by spot */
  const T = 12 * HZ, deep = []; for (let Y = 0; Y + T <= H; Y += T) for (let X = 0; X + T <= W; X += T) { if (used[((Y + T / 2) / HZ | 0) * w + ((X + T / 2) / HZ | 0)] < 1) continue; let n = 1, m = 0; for (let y = Y; y < Y + T; y += 2) for (let x = X; x < X + T; x += 2) { const q = out[y * W + x]; if (q < n) n = q; if (q > m) m = q; } deep.push(m - n); }
  deep.sort((a, b) => a - b); const gain = Math.min(1.8, 1 / (deep[deep.length >> 1] || 1));
  const flat = new Float32Array(W * H); for (let Y = 0; Y < H; Y++) for (let X = 0; X < W; X++) { const x = Math.min(w - 1.001, Math.max(0, (X + .5) / HZ - .5)), y = Math.min(h - 1.001, Math.max(0, (Y + .5) / HZ - .5)), i = x | 0, j = y | 0, u = x - i, v = y - j, k = j * w + i; flat[Y * W + X] = Math.max(0, out[Y * W + X] - 1 + (used[k] * (1 - u) + used[k + 1] * u) * (1 - v) + (used[k + w] * (1 - u) + used[k + w + 1] * u) * v); }
  return { W, H, gain, finger: out, plaque: flat };
}
const sampler = (d, W, H, none) => (x, y) => { const X = x * HZ - .5, Y = y * HZ - .5; if (!(X > 0 && Y > 0 && X < W - 1 && Y < H - 1)) return none; const i = Math.floor(X), j = Math.floor(Y), u = X - i, v = Y - j, k = j * W + i; return (d[k] * (1 - u) + d[k + 1] * u) * (1 - v) + (d[k + W] * (1 - u) + d[k + W + 1] * u) * v; };

/* ---- one curved or flat sheet of triangles from a coarse grid. Cells marked as busy are split finely and
   their neighbors are fanned to meet the extra corners, so there are never gaps between them. */
function sheet(out, D, A, step, busy, corner, { pole, wrap, diagonals }) {
  const { v, tri, edge } = out, nr = D.length - 1, nc = A.length - 1, parts = (L, q) => L.slice(1).map((x, i) => q ? Math.max(1, Math.ceil((x - L[i]) / q - 1e-6)) : 1), sr = parts(D, step[0]), sc = parts(A, step[1]);
  const spread = (L, n) => { const f = [], at = [0]; L.slice(1).forEach((x, i) => { for (let k = 0; k < n[i]; k++) f.push(L[i] + (x - L[i]) * k / n[i]); at.push(f.length); }); f.push(L[L.length - 1]); return [f, at]; };
  const [df, ro] = spread(D, sr), [af, co] = spread(A, sc), W = af.length, id = new Int32Array(df.length * W).fill(-1), add = q => { for (const x of q) v.push(x); return v.length / SIZE - 1; };
  const get = (r, c) => id[r * W + c] < 0 ? id[r * W + c] = add(corner(df[r], af[c])) : id[r * W + c];
  const full = new Uint8Array(nr * nc); if (step[0]) for (let i = 0; i < nr; i++) for (let j = 0; j < nc; j++) { let on = 0; for (let r = ro[i]; r <= ro[i + 1] && !on; r++) for (let c = co[j]; c <= co[j + 1] && !on; c++) on = busy(df[r], af[c]) ? 1 : 0; full[i * nc + j] = on; }
  const is = (i, j) => { if (i < 0 || i >= nr) return 0; if (j < 0 || j >= nc) { if (!wrap) return 0; j = (j + nc) % nc; } return full[i * nc + j]; };
  const across = (i, j) => { const L = [], fine = is(i - 1, j) || is(i, j); for (let c = co[j]; c <= co[j + 1]; c += fine ? 1 : sc[j]) L.push(get(ro[i], c)); return L; };
  const down = (i, j) => { const L = [], fine = is(i, j - 1) || is(i, j); for (let r = ro[i]; r <= ro[i + 1]; r += fine ? 1 : sr[i]) L.push(get(r, co[j])); return L; };
  const line = L => { for (let k = 1; k < L.length; k++) edge.push(L[k - 1], L[k]); };
  for (let i = 0; i < nr; i++) for (let j = 0; j < nc; j++) {
    const left = A[j] < -1e-9, tip = pole && !i;                         /* the two halves mirror each other */
    line(down(i, j)); line(across(i + 1, j)); if (j === nc - 1) line(down(i, nc)); if (!i && !pole) line(across(0, j));
    if (full[i * nc + j]) { for (let r = ro[i]; r < ro[i + 1]; r++) for (let c = co[j]; c < co[j + 1]; c++) { const a = get(r, c), d = get(r + 1, c + 1), e = get(r + 1, c); if (pole && !r) tri.push(a, e, d); else if (left) tri.push(a, e, d, a, d, get(r, c + 1)); else { const b = get(r, c + 1); tri.push(a, e, b, b, e, d); } } continue; }
    const T = across(i, j), B = across(i + 1, j), L = down(i, j), R = down(i, j + 1);
    if (T.length + B.length + L.length + R.length === 8) { const [a, b] = T, [c, d] = B; if (tip) tri.push(a, c, d); else if (left) tri.push(a, c, d, a, d, b); else tri.push(a, c, b, b, c, d); if (diagonals && !tip) edge.push(...(left ? [a, d] : [b, c])); continue; }
    const mid = add(corner((D[i] + D[i + 1]) / 2, (A[j] + A[j + 1]) / 2)), ring = (L, back) => { for (let k = 1; k < L.length; k++) back ? tri.push(mid, L[k], L[k - 1]) : tri.push(mid, L[k - 1], L[k]); };
    ring(L); ring(B); ring(R, true); if (!tip) ring(T, true);
  }
  /* the open edges, with a mark on the corners that belong to the coarse grid */
  const rim = (n, f) => { const L = []; for (let k = 0; k < n; k++) f(k).forEach((q, m, all) => { if (!k || m) L.push([q, m === 0 || m === all.length - 1]); }); return L; };
  return { bottom: rim(nc, j => across(nr, j)), top: rim(nc, j => across(0, j)), left: rim(nr, i => down(i, 0)), right: rim(nr, i => down(i, nc)) };
}
/* the hidden side: a plain coarse grid, then strips that close every open edge */
function backing(out, D, A, corner, pole) {
  const { v, tri } = out, G = D.map((d, i) => A.map(a => { const [p, n] = corner(d, a, i); v.push(...p, -9, -9, 9, 0, ...n); return v.length / SIZE - 1; }));
  for (let i = 0; i < D.length - 1; i++) for (let j = 0; j < A.length - 1; j++) { const a = G[i][j], b = G[i][j + 1], c = G[i + 1][j], d = G[i + 1][j + 1]; if (pole && !i) tri.push(a, d, c); else if (A[j] < -1e-9) tri.push(a, d, c, a, b, d); else tri.push(a, b, c, b, d, c); }
  return G;
}
function join(out, rim, into, n, turn) {
  const { v, tri, edge } = out, put = k => { v.push(v[k * SIZE], v[k * SIZE + 1], v[k * SIZE + 2], -9, -9, 9, 0, ...n); return v.length / SIZE - 1; }, O = rim.map(([k, c]) => [put(k), c]), I = into.map(put), add = (a, b, c) => turn ? tri.push(a, c, b) : tri.push(a, b, c); let m = 0; edge.push(O[0][0], I[0]);
  for (let k = 1; k < O.length; k++) { add(I[m], O[k - 1][0], O[k][0]); edge.push(O[k - 1][0], O[k][0]); if (O[k][1]) { add(I[m], O[k][0], I[m + 1]); edge.push(I[m], I[m + 1]); m++; } }
  edge.push(O[O.length - 1][0], I[m]);
}

/* ---- the models. o: shape, detail 0 to 3, body, wall and width in mm, relief (times real size), mirror */
function finger(o, art) {
  const out = { v: [], tri: [], edge: [] }, MM = o.width / 2, [na, ns] = GRIDS[o.detail], fine = na > 40, [x0, y0, x1, y1] = art.box, w = x1 - x0, h = y1 - y0, room = along(2.9) - .12;
  const k = Math.min(RIDGE / VIEW_SPACING, 2.75 / w, room / h), start = Math.max(.12, Math.min(along(1.45) - h * k / 2, .12 + room - h * k)), flip = o.mirror ? -1 : 1;          /* typical ridge spacing, smaller if the print would not fit */
  const map = (s, a) => [(x0 + x1) / 2 + flip * a * Math.max(.6, (half(s) + pad(s)) / 2) / k, y0 + (along(s) - start) / k], rel = fine ? o.relief : 0, high = rel * REAL_HEIGHT / (LIFE / 2) * art.gain, at = sampler(art.finger, art.W, art.H, 1);
  const depth = d => d >= walk[STEPS] - 1e-9 ? LEN : d > 0 ? atWalk(d) : 0, known = new Map(), S = d => { let s = known.get(d); if (s === undefined) known.set(d, s = depth(d)); return s; };
  let A = Array.from({ length: na + 1 }, (_, j) => (j / na * 2 - 1) * Math.PI), D = Array.from({ length: ns + 1 }, (_, i) => walk[STEPS] * (i === 1 && !fine ? .62 : i) / ns);
  if (o.body === "pad") { const reach = Math.min(2, w * k / 2 / .72 + .05), end = D.findIndex(d => d >= Math.min(walk[STEPS], start + h * k + .04)); A = A.filter(a => Math.abs(a) < reach + 2 * Math.PI / na); if (end > 0) D = D.slice(0, end + 1); }
  const step = high ? RIDGE / FINE[o.detail] : 0;
  const corner = (d, a) => { const s = S(d), [x, y] = map(s, a), n = normal(s, a, fine), p = point(s, a, fine), sink = high ? high * (at(x, y) - 1) * Math.min(1, s * 8) : 0; return [p[0] + n[0] * sink, p[1] + n[1] * sink, p[2] + n[2] * sink, x / art.w, y / art.h, s, Math.PI - Math.abs(a), ...n]; };
  const rims = sheet(out, D, A, [step, step / .92], (d, a) => at(...map(S(d), a)) < .995, corner, { pole: true, wrap: o.body !== "pad", diagonals: !fine });
  let wall = null;
  if (o.body === "solid") { const n = [0, -1, 0], put = p => { out.v.push(...p, -9, -9, 9, 0, ...n); return out.v.length / SIZE - 1; }, c = put([0, -LEN / 2, 0]), L = rims.bottom.map(([q]) => put(out.v.slice(q * SIZE, q * SIZE + 3))); for (let i = 1; i < L.length; i++) out.tri.push(c, L[i], L[i - 1]); }
  else {
    wall = Math.max(.4 / MM, Math.min(o.wall / MM, .295, .365 - high)); const t = wall + high;                   /* a thicker wall would fold over itself inside the tip */
    const G = backing(out, D, A, (d, a, i) => { const s = S(d), p = point(s, a, false, inside), n = normal(s, a, false, inside), q = p.map((x, k) => x - n[k] * t); if (i === D.length - 1) q[1] = LEN / 2 - s; return [q, n.map(x => -x)]; }, true);
    join(out, rims.bottom, G[G.length - 1], [0, -1, 0], true);
    if (o.body === "pad") { const a = A[0], b = A[A.length - 1]; join(out, rims.left, G.map(q => q[0]), [-Math.cos(a), 0, Math.sin(a)], true); join(out, rims.right, G.map(q => q[q.length - 1]), [Math.cos(b), 0, -Math.sin(b)], false); }
  }
  return { ...out, MM, high, wall, rel, top: REAL_HEIGHT / (LIFE / 2) * rel, spacing: VIEW_SPACING * k, solid: SOLID };
}
/* a flat tile with raised ridges; it lies on its back when printed */
function plaque(o, art) {
  const out = { v: [], tri: [], edge: [] }, MM = o.width / 2, edgeW = .14, [x0, y0, x1, y1] = art.box, w = x1 - x0, h = y1 - y0, k = Math.min((2 - 2 * edgeW) / w, 3.4 / h), tall = h * k + 2 * edgeW, flip = o.mirror ? -1 : 1;
  const spacing = VIEW_SPACING * k, top = spacing * REAL_HEIGHT / REAL_SPACING * o.relief, high = top * art.gain, wall = Math.max(.4, Math.min(20, o.wall)) / MM, at = sampler(art.plaque, art.W, art.H, 0), map = (d, a) => [(x0 + x1) / 2 + flip * a / k, y0 + (d - edgeW) / k];
  const n = 48, D = Array.from({ length: Math.round(n * tall / 2) + 1 }, (_, i, r = Math.round(n * tall / 2)) => tall * i / r), A = Array.from({ length: n + 1 }, (_, j) => j / n * 2 - 1), step = high ? spacing / FINE[o.detail] : 0;
  const rims = sheet(out, D, A, [step, step], (d, a) => at(...map(d, a)) > .005, (d, a) => { const [x, y] = map(d, a); return [a, tall / 2 - d, wall / 2 + high * at(x, y), x / art.w, y / art.h, 9, 0, 0, 0, 1]; }, {});
  const G = backing(out, D, A, (d, a) => [[a, tall / 2 - d, -wall / 2], [0, 0, -1]], false);
  join(out, rims.bottom, G[G.length - 1], [0, -1, 0], true); join(out, rims.top, G[0], [0, 1, 0], false); join(out, rims.left, G.map(q => q[0]), [-1, 0, 0], true); join(out, rims.right, G.map(q => q[n]), [1, 0, 0], false);
  return { ...out, MM, high, wall, rel: o.relief, top, spacing, solid: null };
}
function build(o, art) {
  const m = (o.shape === "plaque" ? plaque : finger)(o, art), box = [0, 0, 1, 1]; for (let i = 3; i < m.v.length; i += SIZE) if (m.v[i] > -8) { box[0] = Math.min(box[0], m.v[i]); box[1] = Math.min(box[1], m.v[i + 1]); box[2] = Math.max(box[2], m.v[i]); box[3] = Math.max(box[3], m.v[i + 1]); }
  const cm = m.MM ** 3 / 1000, cm3 = volume(m.v, m.tri), lo = [9, 9, 9], hi = [-9, -9, -9]; for (let i = 0; i < m.v.length; i += SIZE) for (let k = 0; k < 3; k++) { lo[k] = Math.min(lo[k], m.v[i + k]); hi[k] = Math.max(hi[k], m.v[i + k]); }
  return { v: new Float32Array(m.v), tri: new Uint32Array(m.tri), edge: new Uint32Array(m.edge), MM: m.MM, raise: m.high, relief: m.rel, uv: box, options: o,
    facts: { triangles: m.tri.length / 3, cm3: cm3 * cm, saved: m.solid && o.body !== "solid" ? 1 - cm3 / m.solid : null, spacing: m.spacing * m.MM, height: m.top * m.MM, wall: m.wall === null ? null : m.wall * m.MM, size: hi.map((x, k) => (x - lo[k]) * m.MM) } };
}

/* ---- files */
const CRC = Array.from({ length: 256 }, (_, n) => { for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1; return n >>> 0; });
const squeeze = async data => { try { return new Uint8Array(await new Response(new Blob([data]).stream().pipeThrough(new CompressionStream("deflate-raw"))).arrayBuffer()); } catch { return null; } };      /* null in older browsers: stored as is */
async function zip(files) {
  const parts = [], dir = [], enc = new TextEncoder(); let at = 0;
  for (const [name, raw] of files) {
    let c = ~0; for (const b of raw) c = CRC[(c ^ b) & 255] ^ (c >>> 8); c = ~c >>> 0;
    const small = await squeeze(raw), data = small && small.length < raw.length ? small : raw;
    const nm = enc.encode(name), head = (sig, extra) => { const d = new DataView(new ArrayBuffer(extra ? 46 : 30)); d.setUint32(0, sig, true); const o = extra ? 6 : 4; if (extra) d.setUint16(4, 20, true); d.setUint16(o, 20, true); d.setUint16(o + 4, data === raw ? 0 : 8, true); d.setUint16(o + 8, 33, true); d.setUint32(o + 10, c, true); d.setUint32(o + 14, data.length, true); d.setUint32(o + 18, raw.length, true); d.setUint16(o + 22, nm.length, true); if (extra) d.setUint32(42, at, true); return new Uint8Array(d.buffer); };
    dir.push(head(0x02014b50, true), nm); const h = head(0x04034b50, false); parts.push(h, nm, data); at += h.length + nm.length + data.length;
  }
  const size = dir.reduce((n, p) => n + p.length, 0), e = new DataView(new ArrayBuffer(22)); e.setUint32(0, 0x06054b50, true); e.setUint16(8, files.length, true); e.setUint16(10, files.length, true); e.setUint32(12, size, true); e.setUint32(16, at, true);
  return new Uint8Array(await new Blob([...parts, ...dir, e.buffer]).arrayBuffer());
}
const text = L => new TextEncoder().encode(L.join("\n") + "\n");
/* corners in millimeters as a printer sees them: the finger stands on its base, the plaque lies on its back */
function placed(m) {
  const n = m.v.length / SIZE, p = new Float64Array(n * 3), lo = [1e9, 1e9, 1e9], stand = m.options.shape !== "plaque";
  for (let i = 0; i < n; i++) { const [x, y, z] = [m.v[i * SIZE], m.v[i * SIZE + 1], m.v[i * SIZE + 2]]; [x, stand ? -z : y, stand ? y : z].forEach((q, k) => { p[i * 3 + k] = q * m.MM; lo[k] = Math.min(lo[k], q * m.MM); }); }
  for (let i = 0; i < p.length; i++) p[i] = Math.round((p[i] - lo[i % 3]) * 1e4) / 1e4; return p;
}
/* one shared corner per place, and no triangles without area, as 3MF asks */
function weld(p, tri) {
  const seen = new Map(), to = new Uint32Array(p.length / 3), P = [], T = [];
  for (let i = 0; i < to.length; i++) { const k = `${p[i * 3]},${p[i * 3 + 1]},${p[i * 3 + 2]}`; let q = seen.get(k); if (q === undefined) { q = P.length / 3; seen.set(k, q); P.push(p[i * 3], p[i * 3 + 1], p[i * 3 + 2]); } to[i] = q; }
  for (let i = 0; i < tri.length; i += 3) { const a = to[tri[i]], b = to[tri[i + 1]], c = to[tri[i + 2]]; if (a !== b && b !== c && a !== c) T.push(a, b, c); } return [P, T];
}
const FILES = {
  stl(m) {
    const [P, T] = weld(placed(m), m.tri), n = T.length / 3, b = new ArrayBuffer(84 + 50 * n), d = new DataView(b); new Uint8Array(b).set(new TextEncoder().encode("Fingerprint analyzer model, millimeters")); d.setUint32(80, n, true);
    for (let i = 0; i < n; i++) { const [a, q, r] = [T[i * 3] * 3, T[i * 3 + 1] * 3, T[i * 3 + 2] * 3], u = [0, 1, 2].map(k => P[q + k] - P[a + k]), w = [0, 1, 2].map(k => P[r + k] - P[a + k]), N = [u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0]], l = Math.hypot(...N) || 1; let o = 84 + 50 * i; for (const x of N) { d.setFloat32(o, x / l, true); o += 4; } for (const s of [a, q, r]) for (let k = 0; k < 3; k++) { d.setFloat32(o, P[s + k], true); o += 4; } }
    return new Uint8Array(b);
  },
  "3mf"(m) {
    const [P, T] = weld(placed(m), m.tri), L = ['<?xml version="1.0" encoding="UTF-8"?>', '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><metadata name="Application">Fingerprint analyzer</metadata><resources><object id="1" type="model"><mesh><vertices>'];
    for (let i = 0; i < P.length; i += 3) L.push(`<vertex x="${P[i]}" y="${P[i + 1]}" z="${P[i + 2]}"/>`); L.push("</vertices><triangles>");
    for (let i = 0; i < T.length; i += 3) L.push(`<triangle v1="${T[i]}" v2="${T[i + 1]}" v3="${T[i + 2]}"/>`); L.push('</triangles></mesh></object></resources><build><item objectid="1"/></build></model>');
    return zip([["[Content_Types].xml", text(['<?xml version="1.0" encoding="UTF-8"?>', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'])],
      ["_rels/.rels", text(['<?xml version="1.0" encoding="UTF-8"?>', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'])], ["3D/3dmodel.model", text(L)]]);
  },
  /* for 3D programs: y is up, and the texture picture covers the area in m.uv */
  obj(m, png) {
    const v = m.v, f = x => x.toFixed(4), [x0, y0, x1, y1] = m.uv, L = ["# Made by Fingerprint analyzer. Lengths in millimeters.", "mtllib model.mtl", "o print", "usemtl print"], T = [];
    for (let p = 0; p < v.length; p += SIZE) { L.push(`v ${f(v[p] * m.MM)} ${f(v[p + 1] * m.MM)} ${f(v[p + 2] * m.MM)}`); T.push(v[p + 3] < -8 ? "vt 0.002 0.002" : `vt ${((v[p + 3] - x0) / (x1 - x0)).toFixed(5)} ${(1 - (v[p + 4] - y0) / (y1 - y0)).toFixed(5)}`); }
    for (const t of T) L.push(t); for (let i = 0; i < m.tri.length; i += 3) { const [a, b, c] = [m.tri[i] + 1, m.tri[i + 1] + 1, m.tri[i + 2] + 1]; L.push(`f ${a}/${a} ${b}/${b} ${c}/${c}`); }
    return zip([["model.obj", text(L)], ["model.mtl", text(["newmtl print", "Ka 1 1 1", "Kd 1 1 1", "Ks 0 0 0", "map_Kd print.png"])], ["print.png", png]]);
  },
};

/* ---- messages from the page */
let art = null, model = null;
onmessage = async ({ data: q }) => {
  try {
    if (q.art) { art = { ...q.art, ...readHeight(q.art.px, q.art.w, q.art.h) }; postMessage({ id: q.id, art: { W: art.W, H: art.H, finger: art.finger, plaque: art.plaque } }); }
    else if (q.build) { model = build(q.build, art); postMessage({ id: q.id, model }); }
    else if (q.file) { const b = await FILES[q.file](model, q.png); postMessage({ id: q.id, file: b }, [b.buffer]); }
  } catch (e) { postMessage({ id: q.id, error: String(e?.message || e) }); }
};
