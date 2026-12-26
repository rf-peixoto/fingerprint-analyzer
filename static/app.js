"use strict";
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };
const pct = v => Math.round(v * 100) + "%";

const LAYERS = {
  original: ["Original", "Your image, cropped to the usable area, turned upright and scaled to a standard ridge spacing."],
  flattened: ["Evened out", "Lighting and contrast are evened out so faint and dark areas can be treated alike."],
  enhanced: ["Enhanced", "Each spot is filtered along its own ridge direction, which closes small gaps and removes noise."],
  binary: ["Black and white", "Every pixel is decided: ridge or valley."],
  skeleton: ["Thinned to lines", "Ridges reduced to one-pixel lines. Minutiae are where these lines end or split."],
  directions: ["Ridge directions", "Which way the ridges run at each spot. The pattern and the cores come from this map."],
  clarity: ["Clarity map", "How far each area can be trusted. Yellow is clear and dark purple is unreadable."],
  spacing: ["Spacing map", "Distance between ridges compared with the middle value for this print. Yellow is wider and dark purple is tighter."],
  coverage: ["Image coverage", "How many of your images show each spot. Yellow is covered by the most images and dark purple by one."],
  curvature: ["Curvature map", "How sharply the ridges bend. Yellow is a tight bend and dark purple is straight. Cores and deltas stand out."],
};
const KINDS = {
  ending: ["Ridge endings", "#c62f2f", "Ridge ending"], bifurcation: ["Splits", "#1a5fd0", "Split (bifurcation)"], crossover: ["Crossovers", "#8a5a00", "Crossover"],
  core: ["Cores", "#12803c"], delta: ["Deltas", "#a3219b"], crease: ["Possible creases", "#c25a00"], part: ["Small ridge shapes", "#56616f"], pore: ["Pores (open ones in orange)", "#0a7f8c"], border: ["Image borders", "#5b3fc4"],
};
const ABOUT = {
  Loop: "Ridges enter from one side, turn around a core and leave on the same side. Loops are the most common pattern.",
  Whorl: "Ridges circle or spiral around the center. Whorls are the second most common pattern.",
  Arch: "Ridges rise in the middle and cross from side to side. Arches are the rarest basic pattern.",
  Tented: "Like an arch, but with a sharp rise in the middle.",
};
const COLS = [["id", "#"], ["type", "Type"], ["x", "X"], ["y", "Y"], ["angle_deg", "Angle"], ["confidence", "Rating"], ["core_ridge_count", "Ridges to core"],
  ["nearest_point_ridges", "Nearest point, ridges"], ["part_of", "Part of"], ["on_crease", "On crease"], ["seen", "Seen in"]];
const cols = () => COLS.filter(c => c[0] !== "seen" || st.report.merged);
const st = { report: null, img: {}, layer: "original", show: {}, on: null, sort: ["id", 1], min: .5, bad: new Set(), k: 1, x: 0, y: 0,
  files: [], force: new Set(), layers: {}, tool: null, undo: [], redo: [], hover: null, edited: false, cards: [] };
const ICONS = { points: 1, cores: 1, line: 1, alpha: 1 }, icon = { ...ICONS };
try { const q = JSON.parse(localStorage.getItem("icons")) || {}; for (const k in ICONS) if (typeof q[k] === "number" && q[k] >= .2 && q[k] <= 2.5) icon[k] = q[k]; } catch { /* storage may be blocked */ }

/* ---------- tabs, options, file pickers */
$$("[role=tablist]").forEach(list => {
  const tabs = $$("[role=tab]", list), pick = t => tabs.forEach(o => { o.setAttribute("aria-selected", o === t); o.tabIndex = o === t ? 0 : -1; $("#" + o.getAttribute("aria-controls")).hidden = o !== t; });
  tabs.forEach((t, i) => { t.onclick = () => { pick(t); if (t.id === "tab-analyze") draw(); if (t.id.startsWith("ft-")) panel(t.id.slice(3)); };
    t.onkeydown = e => { const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key]; if (d) { const n = tabs[(i + d + tabs.length) % tabs.length]; n.focus(); n.click(); } }; });
});
/* the picture on the left follows the panel on the right */
function panel(name) { st.panel = name; const d = name === "three"; if (name !== "points") setTool(null); $("#view2d").hidden = d; $("#three").hidden = !d; document.dispatchEvent(new CustomEvent("panel", { detail: name })); if (!d) draw(); }
const openPanel = name => { if (st.panel !== name) $("#ft-" + name).click(); };
$("#three-open").onclick = () => { openPanel("three"); $("#th-canvas").focus(); };
$$(".opts").forEach(o => o.append($("#opts").content.cloneNode(true)));
const fa = $("#form-analyze"), fc = $("#form-compare");
const MAX = 10, isImage = f => f.type.startsWith("image/") || /\.(tiff?|bmp|png|jpe?g|webp)$/i.test(f.name);
const drops = (d, fn) => {
  ["dragover", "dragenter"].forEach(e => d.addEventListener(e, ev => { ev.preventDefault(); d.classList.add("over"); }));
  ["dragleave", "drop"].forEach(e => d.addEventListener(e, () => d.classList.remove("over")));
  d.addEventListener("drop", ev => { ev.preventDefault(); ev.stopPropagation(); fn([...ev.dataTransfer.files]); });
};
/* pictures of one finger */
const keepEdits = () => !st.edited || confirm("Running the analysis again discards your edits to the points. Continue?");
function addFiles(list) {
  const project = list.find(f => /\.json$/i.test(f.name)); if (project) return openProject(project);
  const good = list.filter(isImage); if (!good.length) return fail(fa, "Please choose image files.");
  if (!keepEdits()) return;
  if (st.files.length + good.length > MAX) return fail(fa, `Please use at most ${MAX} images of one finger.`);
  st.files.push(...good); analyze();
}
function restart() {
  if (!keepEdits()) return; run++; st.files = []; st.force.clear(); st.ppiRange = null; $("[name=ppi]", fa).value = ""; $$("[data-hint]").forEach(h => h.value = ""); st.report = null;      /* the scale belongs to one print */ st.edited = false; st.cards = [];
  $$(".again, #example", fa).forEach(b => b.disabled = false);
  fetch("/api/forget", { method: "POST" }).catch(() => {}); $("#result").hidden = true; $(".msg", fa.parentElement).hidden = true; layout();
}
function layout() { const on = st.files.length > 0 || !!st.report; $("#home").hidden = on; $("#strip").hidden = !on; ["#download", "#report-open"].forEach(k => $(k).disabled = !st.report); $("#more").parentElement.hidden = on && !st.files.length; }
const picked = i => { const L = [...i.files]; i.value = ""; if (L.length) addFiles(L); };
$("#pick").onchange = e => picked(e.target); $("#more").onchange = e => picked(e.target); $("#restart").onclick = restart;
$("#open").onchange = e => { const f = e.target.files[0]; e.target.value = ""; if (f) openProject(f); };
drops($(".drop.big"), addFiles); drops($("#strip"), addFiles);
["dragover", "drop"].forEach(e => addEventListener(e, ev => ev.preventDefault()));     /* a missed drop must not leave the page */
const urls = new WeakMap(), local = f => { if (!urls.has(f)) urls.set(f, URL.createObjectURL(f)); return urls.get(f); };
const STATE = { waiting: "Waiting", working: "Analyzing", done: "Analyzed", main: "Main image", added: "Added", forced: "Added at your request", left_out: "Left out", failed: "Not readable" };
function cards(list) {
  st.cards = list;
  $("#cards").replaceChildren(...list.map((q, i) => {
    const li = el("li", null, "card " + q.state), im = el("img"), d = el("div"), f = st.files[i]; im.alt = ""; im.className = "thumb";
    im.onerror = () => im.style.visibility = "hidden"; if (q.thumb) im.src = q.thumb; else if (f) im.src = local(f); else im.style.visibility = "hidden";
    const gain = q.new_area >= .005 ? `, ${pct(q.new_area)} new area` : "";
    d.append(el("b", (list.length > 1 ? `${i + 1}. ` : "") + q.name), el("span", STATE[q.state] + gain, "state"));
    if (q.reason && (q.state === "left_out" || q.state === "failed" || q.state === "forced")) d.append(el("small", q.reason));
    if (st.files.length && !["waiting", "working"].includes(q.state)) {
      const b = el("div", null, "cbtns");
      if (q.state === "left_out" && q.can_force) { const u = el("button", "Use anyway"); u.type = "button"; u.onclick = () => { if (keepEdits()) { st.force.add(f); analyze(); } }; b.append(u); }
      const x = el("button", "Remove"); x.type = "button"; x.setAttribute("aria-label", `Remove ${q.name}`);
      x.onclick = () => { if (st.files.length === 1) return restart(); if (keepEdits()) { st.force.delete(f); st.files.splice(i, 1); analyze(); } }; b.append(x); d.append(b);
    }
    li.append(im, d); return li; }));
}
/* comparison pickers hold one picture each */
$$(".drop", fc).forEach(d => {
  const i = $("input", d), b = $("b", d), s = $("small", d), im = $(".thumb", d), t0 = [b.textContent, s.textContent];
  i.onchange = () => { const f = i.files[0]; d.classList.toggle("has", !!f); b.textContent = f ? f.name : t0[0]; s.textContent = f ? "Choose or drop another image" : t0[1];
    im.hidden = !f; im.onerror = () => im.hidden = true; if (f) im.src = local(f); $(".go", fc).disabled = !$$("input[type=file]", fc).every(q => q.files.length); };
  d.put = f => { const t = new DataTransfer(); t.items.add(f); i.files = t.files; i.onchange(); };
  drops(d, L => { if (L[0]) d.put(L[0]); });
});
addEventListener("paste", e => {
  const f = [...(e.clipboardData?.files || [])].find(isImage); if (!f) return;
  if ($("#compare").hidden) addFiles([f]); else ($$(".drop", fc).find(d => !d.classList.contains("has")) || $$(".drop", fc)[1]).put(f);
});
$("#example").onclick = async () => { try { const b = await (await fetch("/static/example.png")).blob(); addFiles([new File([b], "example.png", { type: "image/png" })]); } catch { fail(fa, "The example could not be loaded."); } };
$(".again", fa).onclick = () => { if (keepEdits()) analyze(); };

function fail(form, text) { const m = $(".msg", form.parentElement); m.className = "msg error"; m.textContent = text; m.hidden = false; }
let run = 0;
const wait = ms => new Promise(k => setTimeout(k, ms));
async function send(form, kind, body, busy, done, onProgress = () => {}) {
  const me = ++run, msg = $(".msg", form.parentElement), btns = $$(".go, .again, #example", form);
  msg.className = "msg busy"; msg.textContent = busy; msg.hidden = false; btns.forEach(b => b.disabled = true);
  const ask = async (url, opt) => { const r = await fetch(url, opt), j = await r.json().catch(() => ({ error: "The server sent an unexpected reply." })); if (!r.ok) throw new Error(j.error || "The analysis failed."); return j; };
  try {
    const { job } = await ask("/api/jobs/" + kind, { method: "POST", body });
    for (let t = 150; ; t = Math.min(700, t * 1.4)) {
      await wait(t); if (me !== run) return;
      const j = await ask("/api/jobs/" + job); if (me !== run) return;
      if (j.state === "failed") throw new Error(j.error);
      if (j.state === "done") { await done(j.result); break; }
      onProgress(j); const n = j.images.filter(q => q.state === "done" || q.state === "failed").length;
      msg.textContent = j.step ? j.step + "…" : j.images.length > 1 ? `Analyzed ${n} of ${j.images.length} images…` : busy;
    }
    msg.hidden = true;
  } catch (e) { if (me === run) fail(form, e instanceof TypeError ? "Could not reach the app. Check that it is still running." : e.message); }
  finally { if (me === run) btns.forEach(b => b.disabled = false); }
}
const load = src => new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => no(new Error("An image could not be shown.")); i.src = src; });

/* ---------- one print */
fa.onsubmit = e => e.preventDefault();
function analyze() {
  $("#result").hidden = true; st.edited = false; st.report = null; layout();
  const f = new FormData(fa); ["image", "force"].forEach(k => f.delete(k)); st.files.forEach(q => f.append("image", q, q.name));
  if (st.ppiRange && f.get("ppi")) { f.append("ppi_low", st.ppiRange[0]); f.append("ppi_high", st.ppiRange[1]); }
  f.append("force", st.files.map((q, i) => st.force.has(q) ? i : -1).filter(i => i >= 0).join(","));
  cards(st.files.map(q => ({ name: q.name, state: "waiting" })));
  send(fa, "analyze", f, "Analyzing. This usually takes a few seconds.", j => show(j.report, j.layers),
    j => { if (j.images.length === st.files.length) cards(j.images.map((q, i) => ({ ...q, name: st.files[i].name }))); });
}
async function show(report, layers, saved = {}) {
  const img = {}; await Promise.all(Object.entries(layers).map(async ([k, v]) => img[k] = await load(v)));
  Object.assign(st, { report, layers, img, on: null, k: 1, x: 0, y: 0, bad: new Set(saved.bad || []), undo: [], redo: [], hover: null, edited: false, tool: null });
  if (!img[st.layer]) st.layer = "original";
  if (saved.min) { st.min = saved.min; $("#min").value = saved.min * 100; $("#minout").textContent = pct(saved.min); }
  const one = { name: report.file.filename, state: "main", thumb: null };
  cards(report.images?.length ? report.images : [one]); if (!st.files.length) $$("#cards img").forEach((im, i) => { if (!report.images?.[i]?.thumb) { im.style.visibility = ""; im.src = layers.original; } });
  $(".again", fa).hidden = !st.files.length; $("#detail").hidden = true; setTool(null); layout(); $("#result").hidden = false; render(); draw(); document.dispatchEvent(new Event("newprint"));
}
const visible = () => st.report.minutiae.filter(m => m.confidence >= st.min && !st.bad.has(m.id));

function rows(sel, list) { const d = $(sel); d.replaceChildren(); for (const [k, v] of list) if (v !== null && v !== undefined && v !== "") d.append(el("dt", k), el("dd", v)); }
function render() {
  const r = st.report, g = r.ridges, c = r.capture, f = r.file;
  $("#warnings").replaceChildren(...r.warnings.map(w => el("p", w)));
  $("#pattern").textContent = r.pattern.name + (r.pattern.subtype ? `: ${r.pattern.subtype.toLowerCase()}` : "");
  const key = Object.keys(ABOUT).find(k => r.pattern.name.startsWith(k)); $("#about").textContent = key ? ABOUT[key] : ""; $("#about").hidden = !key;
  $("#reason").textContent = [`${r.pattern.reason} Confidence: ${r.pattern.confidence}.`, r.pattern.subtype_reason, r.pattern.subtype ? "The subtype is a best guess." : ""].filter(Boolean).join(" ");
  showChances(); showFinger(); showTraits($("#traits")); showScale();
  const sp = r.singular_points; rows("#tiles", [["Image quality", `${r.quality.overall} of 100`], ["Points found", visible().length], ["Cores, deltas", `${sp.cores.length}, ${sp.deltas.length}`], [c.scale_known ? "Ridge spacing" : "Print area", c.scale_known && g.spacing_mm ? `${g.spacing_mm} mm` : `${c.scale_known ? "" : "about "}${Math.round(c.usable_area_mm2)} mm²`]]);
  $("#tiles dd").className = r.quality.rating;
  $("#quality").replaceChildren(...r.quality.checks.map(q => { const tr = el("tr"), td = el("td", q.note), th = el("th", q.name); td.append(el("small", q.value)); th.scope = "row"; tr.append(th, el("td", q.status, q.status), td); return tr; }));
  $("#zones").replaceChildren(...[0, 1, 2].map(i => { const tr = el("tr"); r.zones.slice(i * 3, i * 3 + 3).forEach(z => tr.append(el("td", z.clear === null ? `${z.zone}: no print` : `${z.zone}: ${pct(z.clear)}, ${z.points}`))); return tr; }));
  rows("#ridges", [
    ["Ridge spacing", `${g.spacing_px} px` + (g.spacing_mm ? ` (${g.spacing_mm} mm)` : "")], ["Spacing range", `${g.spacing_range_px[0]} to ${g.spacing_range_px[1]} px`],
    ["Ridge width", `${g.width_px} px, ${pct(g.width_share_of_spacing)} of the spacing`], ["Ridge density", g.density_per_25mm2 ? `${g.density_per_25mm2} per 25 mm²` : "needs the real scale"],
    ["Tightest bend", `radius of about ${g.tightest_curve_radius_ridges} ridges`], ["Flow consistency", pct(g.flow_coherence)],
    ["Resolution", `${c.ppi} ppi, ${c.ppi_source}`], ["Usable area", `${areaText(c)}, ${pct(c.usable_area_share_of_image)} of the image`],
    ["Tilt", c.tilt_deg === null ? "not clear from the outline" : `${Math.abs(c.tilt_deg)}° ${c.tilt_deg >= 0 ? "clockwise" : "counterclockwise"}` + (c.straightened_by_deg ? ", corrected" : "")], ["Ridge color", `${c.ridge_color}, ${c.ridge_color_source}`]]);
  bars("#dirs", g.directions, i => `${i * 15}°`, v => pct(v), [0, 3, 6, 9], "Share of the print by ridge direction");
  const multi = (r.images || []).filter(q => q.file), fp = $("#filepick"); $("#whichfile").hidden = multi.length < 2;
  fp.replaceChildren(...multi.map(q => { const o = el("option", `${q.index + 1}. ${q.name}`); o.value = q.index; return o; }));
  if (r.merged) fp.value = r.merged.main; fp.onchange = () => fileInfo(multi.find(q => q.index === +fp.value).file); fileInfo(f);
  $("#layer").replaceChildren(...Object.entries(LAYERS).filter(([k]) => st.img[k]).map(([k, v]) => { const o = el("option", v[0]); o.value = k; return o; }));
  $("#layer").value = st.layer; caption(); $("#where").textContent = r.merged ? "Positions are in pixels of the combined picture, at the scale of the main image." : "Positions are in pixels of your original image."; counts();
}
const areaText = c => c.usable_area_range_mm2 && !c.scale_known ? `about ${c.usable_area_mm2} mm² (likely ${c.usable_area_range_mm2[0]} to ${c.usable_area_range_mm2[1]})` : `about ${c.usable_area_mm2} mm²`;
function showScale() {
  const c = st.report.capture, can = st.files.length > 0, mine = /your hints/.test(c.ppi_source); $("#scalebox").hidden = !!c.scale_known;
  $("#scaletext").textContent = mine ? `Sizes in millimeters use your estimate of ${c.ppi} pixels per inch.` : "The real size is unknown, so sizes in millimeters are estimates. For exact sizes, measure something in the picture, such as a ruler or a coin.";
  $("#scale-open").hidden = !can || !st.img.source; document.dispatchEvent(new Event("scale"));
}
/* range: [low, high] when the number is only an estimate */
function setPpi(v, range = null) { if (!keepEdits()) return false; $("[name=ppi]", fa).value = Math.round(v * 10) / 10; st.ppiRange = range; analyze(); return true; }
$("[name=ppi]", fa).addEventListener("input", () => st.ppiRange = null);
/* study-only hints; also used by the report */
function showTraits(box, plain) {
  const q = st.report.traits; box.replaceChildren(); if (!q) { box.append(el("p", "This project was saved by an older version. Analyze the image again to get these.")); return; }
  const block = (title, d, ...kids) => { const s = el("section", null, "trait keep"); s.append(el("h3", title), ...kids.filter(Boolean)); if (d.caution) s.append(el("p", d.caution, "soft"));
    if (d.sources?.length) { const p = el("p", d.sources.length > 1 ? "Sources: " : "Source: ", "src"); d.sources.forEach(([n, u], i) => { const a = el("a", n); a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer"; if (i) p.append("; "); p.append(a); }); s.append(p); } box.append(s); };
  const ask = d => d.status === "needs_scale" && !plain && st.files.length ? (() => { const p = el("p"), b = el("button", "Set the real scale"); b.type = "button"; b.onclick = () => $("#scale-open").click(); p.append(b); return p; })() : null;
  const x = q.sex, a = q.age, h = q.health, pair = x.status === "ok" ? chanceTable([{ name: "Female", chance: x.female }, { name: "Male", chance: x.male }]) : null;
  block("Sex", x, x.method && el("p", x.method), pair, el("p", (x.density ? `${x.density} ridges per 25 mm². ` : "") + x.text), ask(x));
  block("Age", a, a.method && el("p", a.method), el("p", (a.spacing_mm ? `Ridges are ${a.spacing_mm} mm apart. ` : "") + a.text), a.if_child && el("p", `If this is a child's print, a published formula gives about ${a.if_child.years} years, anywhere from ${a.if_child.low} to ${a.if_child.high}.`), ask(a));
  const ul = el("ul"); h.notes.forEach(t => ul.append(el("li", t))); block("Health: what research reports about this pattern", h, ul);
}
function showChances() {
  const L = (st.report.pattern.chances || []).filter(q => q.chance >= .03), box = $("#chances"); box.hidden = L.length < 2; if (box.hidden) return;
  box.replaceChildren(el("p", "How likely each pattern is"), chanceTable(L));
}
function chanceTable(L) {
  const t = el("table", null, "chances"); L.forEach(q => { const tr = el("tr"), th = el("th", q.name), td = el("td"), b = el("i"); th.scope = "row"; b.style.width = pct(q.chance); td.append(b); tr.append(th, td, el("td", pct(q.chance))); t.append(tr); }); return t;
}
/* On a print, the little finger side is on the right for a right hand. A photo of the finger is mirrored. */
function loopSide(name, hand, photo) { const m = /^Loop, opening (left|right)$/.exec(name); if (!m || !hand) return null; const right = (m[1] === "right") !== !!photo; return right === (hand === "Right") ? "ulnar" : "radial"; }
function fingerName() { const f = st.report.finger || {}; return [f.hand && f.hand.toLowerCase(), f.digit ? f.digit.toLowerCase() : f.hand && "hand"].filter(Boolean).join(" "); }
function sideText() {
  const f = st.report.finger || {}, k = loopSide(st.report.pattern.name, f.hand, f.photo); st.report.pattern.loop_side = k;
  return k ? `This is ${k === "ulnar" ? "an ulnar" : "a radial"} loop: it opens towards the ${k === "ulnar" ? "little finger" : "thumb"}.` + (k === "radial" ? " Radial loops are uncommon and mostly found on index fingers." : "") : "";
}
function showFinger() { const f = st.report.finger || {}; $("#hand").value = f.hand || ""; $("#digit").value = f.digit || ""; $("#photo").checked = !!f.photo; const t = sideText(); $("#side").textContent = t; $("#side").hidden = !t; }
["hand", "digit", "photo"].forEach(k => $("#" + k).onchange = () => { st.report.finger = { hand: $("#hand").value, digit: $("#digit").value, photo: $("#photo").checked }; showFinger(); });
function poreFacts(p) {
  if (!p) return [["Pores", "need a scan of about 900 ppi or more"]]; const about = p.sizes_are_estimates ? "about " : "";
  return [["Pores", `${p.count}, or ${p.per_10_ridge_spacings} per 10 ridge widths of ridge`], ["Open pores", p.open_share == null ? null : pct(p.open_share)], ["Pore size", p.size_um ? `${about}${p.size_um} µm across` : null],
    ["Gap between pores", p.gap_um ? `${about}${p.gap_um} µm along the ridge` : null], ["Ridge edges", p.edge_roughness == null ? null : `${p.edge_roughness < .06 ? "smooth" : p.edge_roughness < .11 ? "slightly uneven" : "ragged"} (${pct(p.edge_roughness)} of the ridge spacing)`], ["Ridge width varies by", p.width_variation == null ? null : pct(p.width_variation)]];
}
function caption() { $("#caption").textContent = st.report.merged && st.layer === "original" ? "Your images joined into one, with the clearest image used at each spot." : LAYERS[st.layer][1]; }
function fileInfo(f) {
  const r = st.report, x = f.pixels;
  const names = { DateTimeOriginal: "Photo taken", DateTime: "File date", ISOSpeedRatings: "ISO", ExposureTime: "Exposure", FNumber: "Aperture", FocalLength: "Focal length", LensModel: "Lens", ImageDescription: "Description" };
  const size = f.file_size_bytes < 1e6 ? `${(f.file_size_bytes / 1024).toFixed(0)} KB` : `${(f.file_size_bytes / 1048576).toFixed(1)} MB`;
  rows("#file", [["Name", f.filename], ["Format", `${f.format}, ${f.color_mode}, ${f.bit_depth}-bit`], ["Dimensions", `${f.width_px} × ${f.height_px} px (${f.megapixels} MP)`], ["File size", `${size}, ${f.bits_per_pixel} bits per pixel`],
    ["Compression", f.compression], ["JPEG quality", f.jpeg_quality_estimate && `about ${f.jpeg_quality_estimate} of 100${f.progressive ? ", progressive" : ""}`], ["DPI in file", f.dpi_tag || "none"], ["Color profile", f.color_profile || "none"],
    ["Transparency", f.transparency ? "yes" : "no"], ["Pages", f.pages > 1 ? `${f.pages}, only the first is analyzed` : null], ...Object.entries(f.exif || {}).map(([k, v]) => [names[k] || k, v]),
    ["Location", f.gps ? `${f.gps[0]}, ${f.gps[1]}. This photo reveals where it was taken.` : null], ["Camera data", Object.keys(f.exif).length ? null : "none in this file"],
    ["Brightness", `average ${x.mean_brightness}, from ${x.darkest} to ${x.brightest} on a 0 to 255 scale`], ["Gray levels", `${x.gray_levels_used} of 256 used`], ["Information", `${x.entropy_bits} bits per pixel (entropy)`],
    ["Pure black, white", `${(x.pure_black_share * 100).toFixed(1)}%, ${(x.pure_white_share * 100).toFixed(1)}% of pixels`], ["Analysis time", `${r.seconds} s`]]);
  const total = x.histogram.reduce((a, b) => a + b, 0);
  bars("#hist", x.histogram.map(v => v / total), i => `${i * 8} to ${i * 8 + 7}`, v => (v * 100).toFixed(1) + "%", [0, 16, 31], "Share of pixels by brightness", i => ({ 0: "0", 16: "128", 31: "255" })[i]);
  $("#hashes").replaceChildren(...[["SHA-512", f.hashes.sha512], ["BLAKE2b", f.hashes.blake2b], ["Perceptual (dHash)", f.hashes.perceptual_dhash]].map(([n, h]) => {
    const d = el("div", null, "hash"), b = el("button", "Copy"); b.type = "button"; b.setAttribute("aria-label", `Copy ${n}`);
    b.onclick = async () => { try { await navigator.clipboard.writeText(h); b.textContent = "Copied"; } catch { getSelection().selectAllChildren($("code", d)); b.textContent = "Selected"; } setTimeout(() => b.textContent = "Copy", 1500); };
    d.append(el("span", n), b, el("code", h)); return d; }));
}
function counts() {
  const r = st.report, m = visible(), n = k => m.filter(q => q.type === k).length, s = r.singular_points, u = r.minutiae_summary;
  const hidden = r.minutiae.filter(q => q.confidence < st.min).length;
  const mg = r.merged, parts = k => r.structures.filter(q => q.kind === k).length, w = r.pattern, mine = r.minutiae.filter(q => q.manual).length;
  rows("#features", [["Minutiae", `${m.length} shown` + (hidden ? `, ${hidden} hidden by rating` : "") + (st.bad.size ? `, ${st.bad.size} marked wrong` : "") + (mine ? `, ${mine} added by you` : "")], ["Rated 85% or more", m.filter(q => q.confidence >= .85).length],
    ["Seen in 2 or more images", mg ? m.filter(q => q.seen_in?.length > 1).length : null], ["Images combined", mg ? `${mg.used} of ${mg.given}, ${mg.area_gain >= .005 ? pct(mg.area_gain) + " more area than the main image alone" : "no extra area"}` : null],
    ["Ridge endings", n("ending")], ["Splits", n("bifurcation")], ["Crossovers", n("crossover")], ["Cores", s.cores.length], ["Deltas", s.deltas.length],
    ["Ridge count", s.core_to_delta_ridge_counts.map(q => `core ${q.core} to delta ${q.delta}: ${q.ridges}`).join(", ") || null], ["Between cores", s.core_to_core_ridges === null ? null : `${s.core_to_core_ridges} ridge${s.core_to_core_ridges === 1 ? "" : "s"}, at an angle of ${s.core_axis_deg}°`],
    ["Whorl tracing", w.tracing ? `${w.tracing}, ${w.tracing_ridges} ridges from the right delta` : null],
    ["Small ridge shapes", ["spur", "bridge", "island", "dot", "enclosure"].map(k => [parts(k), k]).filter(q => q[0]).map(([c, k]) => `${c} ${k}${c > 1 ? "s" : ""}`).join(", ") || "none"],
    ...poreFacts(r.pores),
    ["Possible creases", r.creases.count ? `${r.creases.count} (minutiae on them: ${m.filter(q => q.on_crease).length})` : 0], ["Density", `${(m.length / r.capture.usable_area_mm2 * 100).toFixed(1)} per cm²`]]);
  const have = { ending: n("ending"), bifurcation: n("bifurcation"), crossover: n("crossover"), core: s.cores.length, delta: s.deltas.length, crease: r.creases.count, part: r.structures.length, pore: r.pores?.count, border: mg ? mg.used : 0 };
  $(".toggles").replaceChildren(...Object.keys(KINDS).filter(k => have[k]).map(k => { if (!(k in st.show)) st.show[k] = !["part", "crease", "pore", "border"].includes(k);
    const l = el("label"), i = el("input"), cv = el("canvas"); i.type = "checkbox"; i.checked = st.show[k]; i.onchange = () => { st.show[k] = i.checked; draw(); };
    cv.width = cv.height = 44; cv.style.cssText = "width:22px;height:22px;background:#fff;border-radius:4px"; const c = cv.getContext("2d"); c.scale(2, 2); glyph(c, k, 11, 11, undefined, undefined, 1, PLAIN); l.append(i, cv, `${KINDS[k][0]} (${have[k]})`); return l; }));
  table(); document.dispatchEvent(new Event("points"));
}
function bars(sel, v, name, fmt, ticks, title, tick = name) {
  const NS = "http://www.w3.org/2000/svg", W = 480, H = 110, w = W / v.length, top = Math.max(...v) || 1, box = $(sel), tip = el("div", null, "ctip"); tip.hidden = true;
  const S = (t, a) => { const e = document.createElementNS(NS, t); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const s = S("svg", { viewBox: `0 0 ${W} ${H + 22}`, role: "img", "aria-label": `${title}: ` + v.map((q, i) => `${name(i)} ${fmt(q)}`).join(", ") });
  v.forEach((q, i) => { const g = S("g", {}), h = q / top * (H - 4), r = Math.min(3, h);
    g.append(S("rect", { x: i * w, y: 0, width: w, height: H, fill: "transparent" }), S("rect", { class: "b", x: i * w + 1, y: H - h, width: w - 2, height: h, rx: r }));
    g.onmousemove = e => { const b = box.getBoundingClientRect(); tip.textContent = `${name(i)}: ${fmt(q)}`; tip.hidden = false; tip.style.left = Math.min(e.clientX - b.left + 12, b.width - tip.offsetWidth) + "px"; tip.style.top = e.clientY - b.top - 34 + "px"; };
    g.onmouseleave = () => tip.hidden = true; s.append(g); });
  s.append(S("line", { x1: 0, x2: W, y1: H, y2: H }));
  ticks.forEach(i => { const t = S("text", { x: i * w + w / 2, y: H + 17, "text-anchor": i === 0 ? "start" : i === v.length - 1 ? "end" : "middle" }); t.textContent = tick(i); s.append(t); });
  box.replaceChildren(s, tip);
}

/* ---------- list of points */
const cell = (m, k) => k === "type" ? KINDS[m.type][2] : k === "confidence" ? pct(m[k]) : k === "angle_deg" ? m[k] + "°" : k === "on_crease" ? (m[k] ? "possibly" : "") : k === "part_of" ? m[k] || "" : k === "seen" ? (m.seen_in ? `${m.seen_in.length} of ${m.visible_in.length}` : "–") : m[k] ?? "–";
const order = (m, k) => k === "seen" ? (m.seen_in?.length ?? 0) : m[k] ?? "";
const LIST = [["id", "#"], ["type", "Type"], ["confidence", "Rating"], ["x", "X"], ["y", "Y"], ["angle_deg", "Angle"], ["core_ridge_count", "To core"], ["seen", "Seen in"]], SHORT = { ending: "Ending", bifurcation: "Split", crossover: "Crossover" };      /* the rest is in the details and the exports */
const list = () => LIST.filter(c => c[0] !== "seen" || st.report.merged);
function table() {
  const [key, dir] = st.sort, tr = el("tr");
  list().forEach(([k, name]) => { const th = el("th"), b = el("button", name + (k === key ? (dir > 0 ? " ↑" : " ↓") : "")); b.type = "button"; th.setAttribute("aria-sort", k === key ? (dir > 0 ? "ascending" : "descending") : "none");
    b.onclick = () => { st.sort = [k, k === key ? -dir : ["confidence", "on_crease", "seen", "part_of"].includes(k) ? -1 : 1]; table(); }; th.append(b); tr.append(th); });
  $("#minutiae thead").replaceChildren(tr);
  const all = st.report.minutiae.filter(m => m.confidence >= st.min).sort((a, b) => (order(a, key) > order(b, key) ? 1 : order(a, key) < order(b, key) ? -1 : 0) * dir);
  $("#listtitle").textContent = `Minutiae (${visible().length})`;
  $("#minutiae tbody").replaceChildren(...all.map(m => { const t = el("tr"); t.dataset.id = m.id; t.classList.toggle("on", m.id === st.on); t.classList.toggle("no", st.bad.has(m.id));
    list().forEach(([k]) => t.append(el("td", k === "type" ? SHORT[m.type] : cell(m, k)))); t.onclick = () => pick(m.id, true); t.onmouseenter = () => { st.hover = m.id; draw(); }; t.onmouseleave = () => { st.hover = null; draw(); }; return t; }));
}
const word = (v, a, b, w) => v >= b ? w[2] : v >= a ? w[1] : w[0];
function pick(id, center) {
  const m = st.report.minutiae.find(q => q.id === id); st.on = m ? id : null; $("#detail").hidden = !m; $("#nopick").hidden = !!m;
  $$("#minutiae tbody tr").forEach(t => t.classList.toggle("on", +t.dataset.id === id));
  if (m) {
    openPanel("points"); const line = $("#minutiae tr.on"), room = $("#p-points .scroll"); if (line && (line.offsetTop < room.scrollTop + 40 || line.offsetTop + line.offsetHeight > room.scrollTop + room.clientHeight)) room.scrollTop = line.offsetTop - room.clientHeight / 2;
    if (!st.show[m.type]) { st.show[m.type] = true; counts(); }
    const e = m.evidence || {}, no = st.bad.has(id), all = m.visible_in?.length, has = v => v !== null && v !== undefined;
    $("#dtitle").textContent = `#${m.id} ${KINDS[m.type][2]}`;
    $("#dtext").textContent = (m.manual ? "You added this point." : `About ${pct(m.confidence)} likely to be a real point.` + (m.moved ? " You moved it." : "") + (m.retyped ? " You changed its type." : "") + (m.on_crease ? " It lies on a possible crease, where ridges can seem to end." : "")) + (no ? " You marked it as wrong." : "");
    rows("#dfacts", [["Seen in", all ? `${m.seen_in.length} of the ${all} ${all > 1 ? "images" : "image"} that show this spot` + (m.seen_in.length ? ` (${m.seen_in.map(k => k + 1).join(", ")})` : "") : null],
      ["Ink on the ridge", has(e.ink) ? `${pct(e.ink)}, ${word(e.ink, .65, .8, ["mostly missing", "patchy", "solid"])}` : null], ["Clarity nearby", has(e.clarity) ? `${pct(e.clarity)}, ${word(e.clarity, .5, .8, ["poor", "fair", "good"])}` : null],
      ["Stability", has(e.stability) ? `${pct(e.stability)}, ${word(e.stability, .4, .8, ["disappears with other settings", "shifts with other settings", "stays with other settings"])}` : null],
      ["Position", `x ${m.x}, y ${m.y}, angle ${m.angle_deg}°`], ["Ridges to core", m.core_ridge_count], ["Part of", m.part_of],
      ["Ridges to neighbors", m.neighbors?.length ? m.neighbors.map(q => `#${q.id}: ${q.ridges}`).join(", ") : null]]);
    $("#reject").textContent = m.manual ? "Delete this point" : no ? "Restore this point" : "Mark as wrong";
    $("#retype").hidden = m.type === "crossover"; $("#retype").textContent = m.type === "ending" ? "Change to split" : "Change to ending"; $("#flip").hidden = !m.manual;
    if (center && st.k > 1) { const v = fit(); st.x = v.cw / 2 - m.view.x * v.s * st.k; st.y = v.ch / 2 - m.view.y * v.s * st.k; }
  }
  draw();
}
/* ---------- editing */
const HELP = { move: "Drag a point to move it. Select one to change its type or mark it as wrong.", ending: "Click where a ridge ends.", bifurcation: "Click where a ridge splits." };
const snap = () => JSON.stringify({ m: st.report.minutiae, bad: [...st.bad] }), history = () => { $("#undo").disabled = !st.undo.length; $("#redo").disabled = !st.redo.length; st.edited = !!st.undo.length; };
function remember() { st.undo.push(snap()); if (st.undo.length > 100) st.undo.shift(); st.redo = []; history(); }
function travel(from, to) { if (!from.length) return; to.push(snap()); const q = JSON.parse(from.pop()); st.report.minutiae = q.m; st.bad = new Set(q.bad); history(); counts(); pick(q.m.some(m => m.id === st.on) ? st.on : null); }
function setTool(t) {
  st.tool = t; $("#edit").setAttribute("aria-pressed", !!t); $("#edit").textContent = t ? "Done editing" : "Edit points"; $("#editbar").hidden = !t; $("#edithelp").hidden = !t; $("#undo").disabled = !st.undo.length; $("#redo").disabled = !st.redo.length;
  $$("[data-tool]").forEach(b => b.setAttribute("aria-pressed", b.dataset.tool === t)); $("#edithelp").textContent = HELP[t] || "";
}
$("#edit").onclick = () => setTool(st.tool ? null : "move"); $$("[data-tool]").forEach(b => b.onclick = () => setTool(b.dataset.tool));
$("#undo").onclick = () => travel(st.undo, st.redo); $("#redo").onclick = () => travel(st.redo, st.undo);
addEventListener("keydown", e => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey || !st.report || $("#analyze").hidden || !$("#report").hidden || !$("#scale").hidden || e.target.matches("textarea, input:not([type=checkbox]):not([type=range])")) return;
  const k = e.key.toLowerCase(), redo = k === "y" || (k === "z" && e.shiftKey); if (k !== "z" && !redo) return; e.preventDefault(); redo ? travel(st.redo, st.undo) : travel(st.undo, st.redo);
});
const byId = id => st.report.minutiae.find(m => m.id === id);
function place(m) {                          /* picture position -> position in the original image */
  const f = st.report.frame, [a, b] = f.view_to_image, { x, y } = m.view, one = v => Math.round(v * 10) / 10;
  m.x = one(a[0] * x + a[1] * y + a[2]); m.y = one(b[0] * x + b[1] * y + b[2]);
  m.angle_deg = ((Math.round(-(m.view.a * 180 / Math.PI) - f.turned_deg) % 360) + 360) % 360; m.neighbors = []; m.core_ridge_count = null; m.nearest_point_ridges = null; m.part_of = null;
}
function addPoint(type, x, y) {
  const g = st.report.direction_grid, row = g.rows[Math.min(g.rows.length - 1, Math.floor(y / g.step))] || [], d = row[Math.min(row.length - 1, Math.floor(x / g.step))];
  remember(); const m = { id: Math.max(0, ...st.report.minutiae.map(q => q.id)) + 1, type, confidence: 1, manual: true, on_crease: false, view: { x: Math.round(x), y: Math.round(y), a: (d >= 0 ? d : 0) * Math.PI / 180 } };
  place(m); st.report.minutiae.push(m); st.show[type] = true; counts(); pick(m.id);
}
$("#reject").onclick = () => { const i = st.on, m = byId(i); remember(); if (m.manual) { st.report.minutiae = st.report.minutiae.filter(q => q !== m); st.bad.delete(i); counts(); return pick(null); } st.bad.has(i) ? st.bad.delete(i) : st.bad.add(i); counts(); pick(i); };
$("#retype").onclick = () => { remember(); const m = byId(st.on); m.type = m.type === "ending" ? "bifurcation" : "ending"; if (!m.manual) m.retyped = !m.retyped; counts(); pick(m.id); };
$("#flip").onclick = () => { remember(); const m = byId(st.on); m.view.a = (m.view.a + Math.PI) % (2 * Math.PI); place(m); counts(); pick(m.id); };
$$("[data-icon]").forEach(i => { const o = i.nextElementSibling, put = () => { i.value = icon[i.dataset.icon]; o.textContent = pct(icon[i.dataset.icon]); }; put(); i.put = put;
  i.oninput = () => { icon[i.dataset.icon] = +i.value; o.textContent = pct(+i.value); try { localStorage.setItem("icons", JSON.stringify(icon)); } catch { /* keep for this visit */ } draw(); }; });
$("#iconreset").onclick = () => { Object.assign(icon, ICONS); $$("[data-icon]").forEach(i => i.put()); try { localStorage.removeItem("icons"); } catch { /* nothing to clear */ } draw(); };
$("#close").onclick = () => pick(null);
function step(d) { const L = st.report.minutiae.filter(m => m.confidence >= st.min && st.show[m.type]); if (!L.length) return; const i = L.findIndex(m => m.id === st.on); pick(L[i < 0 ? 0 : (i + d + L.length) % L.length].id, true); }
$("#prev").onclick = () => step(-1); $("#next").onclick = () => step(1);
$("#min").oninput = e => { st.min = e.target.value / 100; $("#minout").textContent = e.target.value + "%"; if (st.on && !st.report.minutiae.some(m => m.id === st.on && m.confidence >= st.min)) pick(null); counts(); draw(); };

/* ---------- drawing */
function path(c, k, x, y, r) {
  c.beginPath();
  if (k === "bifurcation") c.rect(x - r, y - r, 2 * r, 2 * r);
  else if (k === "crossover") { c.moveTo(x, y - r * 1.4); c.lineTo(x + r * 1.4, y); c.lineTo(x, y + r * 1.4); c.lineTo(x - r * 1.4, y); c.closePath(); }
  else if (k === "core" || k === "delta") { const n = k === "core" ? 10 : 3; for (let i = 0; i < n; i++) { const q = k === "core" && i % 2 ? r * .45 : r, a = -Math.PI / 2 + i * 2 * Math.PI / n; c.lineTo(x + q * Math.cos(a), y + q * Math.sin(a)); } c.closePath(); }
  else c.arc(x, y, r, 0, 7);
}
const PLAIN = { points: 1, cores: 1, line: 1, alpha: 1 };
function glyph(c, k, x, y, r, a, dim = 1, z = icon) {
  const big = k === "core" || k === "delta", solid = big || k === "part", col = KINDS[k][1]; c.globalAlpha = z.alpha;
  if (k === "crease" || k === "border") { c.strokeStyle = col; c.lineWidth = 2.5; if (k === "crease") c.setLineDash([5, 3]); c.beginPath(); c.moveTo(x - 8, y + 3); c.lineTo(x + 8, y - 3); c.stroke(); c.setLineDash([]); c.globalAlpha = 1; return; }
  if (k === "pore") { c.beginPath(); c.arc(x, y, 2.2 * z.points, 0, 7); c.lineWidth = 1.2 * z.line; c.strokeStyle = dim === 1 && z !== PLAIN ? "#d97000" : col; c.stroke(); c.globalAlpha = 1; return; }
  r = (r || (big ? 9 : k === "part" ? 3.5 : 5)) * (big ? z.cores : z.points);
  const w = 2 * z.line, trace = () => { path(c, k, x, y, r); if (a !== undefined) { c.moveTo(x + r * Math.cos(a), y + r * Math.sin(a)); c.lineTo(x + r * 2.4 * Math.cos(a), y + r * 2.4 * Math.sin(a)); } };
  trace(); c.lineWidth = w + 2.5; c.strokeStyle = "#fff"; c.stroke(); c.globalAlpha = dim * z.alpha;
  if (solid) { c.fillStyle = col; c.fill(); } else { trace(); c.lineWidth = w; c.strokeStyle = col; c.stroke(); } c.globalAlpha = 1;
}
function line2(c, pts, col, w, dash = []) { for (const [q, s] of [[w + 3, "#fff"], [w, col]]) { c.lineWidth = q; c.strokeStyle = s; c.setLineDash(dash); c.beginPath(); pts.forEach(p => c.lineTo(...p)); c.stroke(); } c.setLineDash([]); }
function label(c, text, x, y, col, size = 13) { c.font = `600 ${size}px system-ui, sans-serif`; c.textAlign = "center"; c.textBaseline = "middle"; c.lineWidth = 4; c.strokeStyle = "#fff"; c.strokeText(text, x, y); c.fillStyle = col; c.fillText(text, x, y); }
function paint(c, f) {                       /* f maps picture coordinates to the canvas */
  const r = st.report;
  if (st.show.border && r.merged) for (const q of r.images) if (q.outline?.length) { const L = q.outline.map(p => f(...p)); line2(c, [...L, L[0]], KINDS.border[1], 1.5); const t = L.reduce((a, b) => b[1] < a[1] ? b : a); label(c, q.index + 1, t[0], t[1] + 12 + 14 * (q.index % 3), KINDS.border[1]); }
  if (st.show.crease) for (const q of r.creases.lines) line2(c, [f(q.view[0], q.view[1]), f(q.view[2], q.view[3])], KINDS.crease[1], 3 * icon.line, [9, 5]);
  if (st.show.pore && r.pores) for (const [x, y, open] of r.pores.view) glyph(c, "pore", ...f(x, y), undefined, undefined, open);
  if (st.show.part) for (const p of r.structures) glyph(c, "part", ...f(p.view.x, p.view.y));
  const s = byId(st.on); if (s?.neighbors?.length) for (const q of s.neighbors) { const o = byId(q.id); if (!o) continue; const a = f(s.view.x, s.view.y), b = f(o.view.x, o.view.y); line2(c, [a, b], "#e08a00", 1.5); label(c, q.ridges, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, "#7a4a00"); }
  for (const m of r.minutiae) if (st.show[m.type] && m.confidence >= st.min) { const [x, y] = f(m.view.x, m.view.y), k = 5 * icon.points;
    if (st.bad.has(m.id)) for (const [w, col] of [[4.5, "#fff"], [2, "#56616f"]]) { c.lineWidth = w; c.strokeStyle = col; c.beginPath(); c.moveTo(x - k, y - k); c.lineTo(x + k, y + k); c.moveTo(x + k, y - k); c.lineTo(x - k, y + k); c.stroke(); }
    else glyph(c, m.type, x, y, 5, m.view.a, .35 + .65 * Math.min(1, Math.max(0, (m.confidence - .35) / .6))); }
  for (const k of ["core", "delta"]) if (st.show[k]) for (const p of r.singular_points[k + "s"]) glyph(c, k, ...f(p.view.x, p.view.y));
}
function fit() { const b = $("#canvas").getBoundingClientRect(), v = st.report.view, s = Math.min(b.width / v.width, b.height / v.height) * .98; return { cw: b.width, ch: b.height, s, b }; }
function clampView(v) { const w = st.report.view.width * v.s * st.k, h = st.report.view.height * v.s * st.k, q = (p, size, room) => size <= room ? (room - size) / 2 : Math.min(0, Math.max(room - size, p)); st.x = q(st.x, w, v.cw); st.y = q(st.y, h, v.ch); }
function draw() {
  if (!st.report || $("#result").hidden || $("#analyze").hidden) return;
  const cv = $("#canvas"), c = cv.getContext("2d"), v = fit(), d = Math.max(devicePixelRatio || 1, 1.5); if (!v.cw) return;
  clampView(v); cv.width = v.cw * d; cv.height = v.ch * d; c.setTransform(d, 0, 0, d, 0, 0); c.imageSmoothingQuality = "high"; cv.classList.toggle("zoomed", st.k > 1);
  const z = v.s * st.k; c.drawImage(st.img[st.layer], st.x, st.y, st.report.view.width * z, st.report.view.height * z);
  const f = (x, y) => [st.x + (x + .5) * z, st.y + (y + .5) * z]; paint(c, f);
  const s = st.report.minutiae.find(m => m.id === st.on); if (s) { const [x, y] = f(s.view.x, s.view.y); for (const [w, col] of [[7, "#fff"], [3.5, "#e08a00"]]) { c.lineWidth = w; c.strokeStyle = col; c.beginPath(); c.arc(x, y, Math.max(12, 5 * icon.points + 11), 0, 7); c.stroke(); } }
  const o = st.hover !== st.on && byId(st.hover); if (o) { const [x, y] = f(o.view.x, o.view.y); for (const [w, col] of [[5, "#fff"], [2, "#1b2430"]]) { c.lineWidth = w; c.strokeStyle = col; c.beginPath(); c.arc(x, y, Math.max(12, 5 * icon.points + 11), 0, 7); c.stroke(); } }
  $("#zout").disabled = st.k <= 1; $("#zin").disabled = st.k >= 10;
}
function zoom(k, px, py) { const v = fit(); px = px ?? v.cw / 2; py = py ?? v.ch / 2; const n = Math.min(10, Math.max(1, st.k * k)), q = n / st.k; st.x = px - (px - st.x) * q; st.y = py - (py - st.y) * q; st.k = n; draw(); }
$("#zin").onclick = () => zoom(1.6); $("#zout").onclick = () => zoom(1 / 1.6); $("#zfit").onclick = () => { st.k = 1; draw(); };
$("#layer").onchange = e => { st.layer = e.target.value; caption(); draw(); };
new ResizeObserver(draw).observe($(".stage"));

const cv = $("#canvas"), ptr = new Map(); let moved = 0, gap = 0, held = null, dragging = false;
const spot = e => { const v = fit(), z = v.s * st.k; return [(e.clientX - v.b.left - st.x) / z - .5, (e.clientY - v.b.top - st.y) / z - .5]; };
const inside = (x, y) => x >= 0 && y >= 0 && x < st.report.view.width && y < st.report.view.height;
function nearest(e) { const v = fit(), z = v.s * st.k, x = e.clientX - v.b.left, y = e.clientY - v.b.top; let best = null, d = (e.pointerType === "touch" ? 24 : 14) * (st.tool === "ending" || st.tool === "bifurcation" ? .5 : 1);
  for (const m of st.report.minutiae) if (st.show[m.type] && m.confidence >= st.min) { const q = Math.hypot(st.x + (m.view.x + .5) * z - x, st.y + (m.view.y + .5) * z - y); if (q < d) { d = q; best = m; } } return best; }
const near2 = e => { const [x, y] = spot(e), z = fit().s * st.k; return st.report.structures.find(q => Math.hypot(q.view.x - x, q.view.y - y) * z < 10); };
cv.onpointerdown = e => { ptr.set(e.pointerId, [e.clientX, e.clientY]); moved = 0; gap = 0; held = st.tool === "move" && ptr.size === 1 ? nearest(e) : null; if (held) cv.setPointerCapture(e.pointerId); if (st.k > 1 || ptr.size > 1) cv.setPointerCapture(e.pointerId); };
cv.onpointermove = e => {
  const p = ptr.get(e.pointerId), t = $("#tip");
  if (p) { const dx = e.clientX - p[0], dy = e.clientY - p[1]; moved += Math.abs(dx) + Math.abs(dy); ptr.set(e.pointerId, [e.clientX, e.clientY]); t.hidden = true;
    if (held && ptr.size === 1) { if (moved < 5 && !dragging) return; const [x, y] = spot(e); if (!inside(x, y)) return;
      if (!dragging) { remember(); dragging = true; held = byId(held.id); held.moved = !held.manual; st.on = held.id; }
      held.view.x = Math.round(x); held.view.y = Math.round(y); draw(); return; }
    if (ptr.size === 2) { const [a, b] = [...ptr.values()], g = Math.hypot(a[0] - b[0], a[1] - b[1]), r = cv.getBoundingClientRect(); if (gap) zoom(g / gap, (a[0] + b[0]) / 2 - r.left, (a[1] + b[1]) / 2 - r.top); gap = g; }
    else if (st.k > 1) { st.x += dx; st.y += dy; draw(); } return; }
  const m = nearest(e), q = !m && st.show.part && near2(e); t.hidden = !m && !q; if (t.hidden) return;
  t.textContent = m ? `#${m.id} ${KINDS[m.type][2]}, ${m.manual ? "added by you" : "rated " + pct(m.confidence)}` : q.kind[0].toUpperCase() + q.kind.slice(1);
  const b = cv.getBoundingClientRect(); t.style.left = Math.max(0, Math.min(e.clientX - b.left + 14, b.width - t.offsetWidth - 6)) + "px"; t.style.top = Math.min(e.clientY - b.top + 16, b.height - 36) + "px";
};
cv.onpointerup = e => {
  const had = ptr.delete(e.pointerId); gap = 0;
  if (dragging) { dragging = false; place(held); counts(); pick(held.id); held = null; return; } held = null;
  if (!had || moved >= 6) return; const m = nearest(e), [x, y] = spot(e);
  if (!m && (st.tool === "ending" || st.tool === "bifurcation") && inside(x, y)) addPoint(st.tool, x, y); else pick(m?.id ?? null);
};
cv.onpointercancel = e => { ptr.delete(e.pointerId); if (dragging) { dragging = false; place(held); counts(); } held = null; }; cv.onpointerleave = e => { $("#tip").hidden = true; if (!cv.hasPointerCapture(e.pointerId)) ptr.delete(e.pointerId); };
cv.ondblclick = e => { if (st.tool) return; const b = cv.getBoundingClientRect(); zoom(2, e.clientX - b.left, e.clientY - b.top); };
cv.addEventListener("wheel", e => { if (!e.ctrlKey && !e.metaKey) return; e.preventDefault(); const b = cv.getBoundingClientRect(); zoom(Math.exp(-e.deltaY / 250), e.clientX - b.left, e.clientY - b.top); }, { passive: false });
cv.onkeydown = e => { const a = { ArrowRight: () => step(1), ArrowLeft: () => step(-1), "+": () => zoom(1.6), "=": () => zoom(1.6), "-": () => zoom(1 / 1.6), "0": () => $("#zfit").click(), Escape: () => pick(null), Delete: () => st.on && $("#reject").click()}[e.key]; if (a && !e.ctrlKey && !e.metaKey) { e.preventDefault(); a(); } };

/* ---------- downloads */
function save(blob, ext) { const a = el("a"), u = URL.createObjectURL(blob); a.href = u; a.download = (st.report.file.filename.replace(/\.[^.]*$/, "") || "fingerprint") + "-analysis." + ext; a.click(); setTimeout(() => URL.revokeObjectURL(u), 1000); }
function isoTemplate() {                      /* ISO/IEC 19794-2:2005 finger minutiae record */
  const r = st.report, L = visible().sort((a, b) => b.confidence - a.confidence).slice(0, 255), n = 24 + 4 + 6 * L.length + 2, b = new DataView(new ArrayBuffer(n)); let p = 0;
  const u8 = v => b.setUint8(p++, v), u16 = v => { b.setUint16(p, Math.max(0, Math.min(65535, Math.round(v)))); p += 2; };
  for (const ch of "FMR\0 20\0") u8(ch.charCodeAt(0));
  b.setUint32(p, n); p += 4; u16(0); u16(r.frame.width); u16(r.frame.height); u16(r.capture.ppi / 2.54); u16(r.capture.ppi / 2.54); u8(1); u8(0);
  u8(0); u8(0); u8(r.quality.overall); u8(L.length);
  const c14 = v => Math.max(0, Math.min(16383, Math.round(v)));
  for (const m of L) { u16(({ ending: 1, bifurcation: 2 }[m.type] || 0) * 16384 + c14(m.x)); u16(c14(m.y)); u8(Math.round(m.angle_deg * 256 / 360) % 256); u8(Math.round(m.confidence * 100)); }
  u16(0); return new Blob([b.buffer], { type: "application/octet-stream" });
}
const SAVE = {
  json: () => save(new Blob([JSON.stringify({ ...st.report, minutiae: visible(), review: { hidden_below_rating: st.min, marked_wrong: [...st.bad] } }, null, 2)], { type: "application/json" }), "json"),
  csv: () => save(new Blob([[cols().map(c => c[0]), ...visible().map(m => cols().map(c => c[0] === "seen" ? (m.seen_in ? `${m.seen_in.length} of ${m.visible_in.length}` : "") : m[c[0]] ?? ""))].map(r => r.join(",")).join("\r\n")], { type: "text/csv" }), "csv"),
  fmr: () => save(isoTemplate(), "fmr"),
  png: () => { const v = st.report.view, z = 2.5, o = el("canvas"), c = o.getContext("2d"); o.width = v.width * z; o.height = v.height * z; c.imageSmoothingQuality = "high"; c.drawImage(st.img[st.layer], 0, 0, o.width, o.height); paint(c, (x, y) => [(x + .5) * z, (y + .5) * z]); o.toBlob(b => save(b, "png")); },
};
const project = () => ({ app: "fingerprint-analyzer", version: 1, report: st.report, layers: st.layers, bad: [...st.bad], min: st.min });
SAVE.project = () => { save(new Blob([JSON.stringify(project())], { type: "application/json" }), "project.json"); st.edited = false; };
async function openProject(file) {
  try {
    const p = file instanceof File ? JSON.parse(await file.text()) : file, ok = p?.app === "fingerprint-analyzer" && p.version === 1 && p.report?.minutiae && p.report.view && p.layers?.original && Object.values(p.layers).every(v => typeof v === "string" && v.startsWith("data:image/png;base64,"));
    if (!ok) throw new Error(); if (!keepEdits()) return; run++; st.files = []; st.force.clear(); $(".msg", fa.parentElement).hidden = true;
    for (const q of p.report.images || []) if (typeof q.thumb !== "string" || !q.thumb.startsWith("data:image/png;base64,")) q.thumb = null;
    await show(p.report, p.layers, { bad: p.bad, min: p.min });
  } catch { fail(fa, "This is not a project file saved by this app."); }
}
$("#download").onchange = e => { const k = e.target.value; e.target.value = ""; SAVE[k]?.(); };

/* ---------- two prints */
fc.onsubmit = e => {
  e.preventDefault(); $("#cmp").hidden = true;
  send(fc, "compare", new FormData(fc), "Comparing. This usually takes a few seconds.", async j => {
    const [ia, ib] = await Promise.all([load(j.a.image), load(j.b.image)]), r = j.result, cv = $("#pairs"), c = cv.getContext("2d"), space = 60, Z = 2;
    $("#verdict").textContent = { similar: "Likely the same finger", inconclusive: "Inconclusive", different: "Likely different fingers" }[r.verdict];
    $("#explain").textContent = `${r.explanation} ${r.matched} points matched, out of ${r.overlap_a} and ${r.overlap_b} in the area both prints share. The ridges coincide over ${pct(r.agreement)} of what a perfect overlay would give. The point score is ${r.score} of 100.`;
    $(".scale").dataset.v = r.verdict; $(".scale").setAttribute("aria-label", $("#verdict").textContent);
    cv.width = (j.a.view.width + j.b.view.width + space) * Z; cv.height = Math.max(j.a.view.height, j.b.view.height) * Z; c.fillStyle = "#fff"; c.fillRect(0, 0, cv.width, cv.height); c.globalAlpha = .55;
    const dx = j.a.view.width + space; c.drawImage(ia, 0, 0, j.a.view.width * Z, j.a.view.height * Z); c.drawImage(ib, dx * Z, 0, j.b.view.width * Z, j.b.view.height * Z); c.globalAlpha = 1;
    const A = new Map(j.a.minutiae.map(m => [m.id, m])), B = new Map(j.b.minutiae.map(m => [m.id, m])), ma = new Set(r.pairs.map(p => p[0])), mb = new Set(r.pairs.map(p => p[1]));
    c.lineWidth = 2; r.pairs.forEach(([i, k], n) => { const p = A.get(i), q = B.get(k); c.strokeStyle = `hsl(${n * 137 % 360} 70% 38% / .75)`; c.beginPath(); c.moveTo(p.x * Z, p.y * Z); c.lineTo((q.x + dx) * Z, q.y * Z); c.stroke(); });
    for (const [list, set, off] of [[j.a.minutiae, ma, 0], [j.b.minutiae, mb, dx]]) for (const m of list) { path(c, m.type, (m.x + off) * Z, m.y * Z, 7); c.lineWidth = 5.5; c.strokeStyle = "#fff"; c.stroke(); c.lineWidth = 2.6; c.strokeStyle = set.has(m.id) ? "#12803c" : "#7b8794"; c.stroke(); }
    $("#cmpnote").textContent = `Green points matched and gray points did not. Left: ${j.a.file}, ${j.a.pattern}, quality ${j.a.quality}. Right: ${j.b.file}, ${j.b.pattern}, quality ${j.b.quality}. ` + [...new Set([...j.a.warnings, ...j.b.warnings])].join(" ");
    st.compared = j; $("#cmp").hidden = false;
  });
};
addEventListener("beforeunload", e => { if (st.edited) e.preventDefault(); });
