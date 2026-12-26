"use strict";
/* Builds a document meant to be read on paper, separate from the working page. */
(() => {
  const paper = $("#paper"), dlg = $("#report"); let build = null, back = null, title0 = document.title, fileName = "";
  const add = (parent, ...kids) => { parent.append(...kids.filter(k => k !== null && k !== undefined)); return parent; };
  const P = (t, c) => el("p", t, c), H = (n, t, c) => el("h" + n, t, c), today = () => new Date().toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
  const n = (c, one, many = one + "s") => `${c} ${c === 1 ? one : many}`, cap = t => t[0].toUpperCase() + t.slice(1);
  const list = a => a.length < 2 ? a.join("") : a.slice(0, -1).join(", ") + " and " + a[a.length - 1];
  function facts(rows) { const t = el("table", null, "keep"); rows.filter(q => q[1] !== null && q[1] !== undefined && q[1] !== "").forEach(([k, v]) => { const tr = el("tr"), th = el("th", k); th.scope = "row"; tr.append(th, el("td", String(v))); t.append(tr); }); return t; }
  function figure(src, text, cls) { const f = el("figure", null, cls), i = el("img"); i.src = src; i.alt = text; f.append(i); if (text) f.append(el("figcaption", text)); return f; }

  /* the print with its marks, drawn with standard icon sizes whatever the screen settings are */
  function picture(layer, marks, numbers) {
    const v = st.report.view, z = 2.4, o = el("canvas"), c = o.getContext("2d"), keep = { icon: { ...icon }, show: { ...st.show }, on: st.on }; o.width = v.width * z; o.height = v.height * z;
    c.imageSmoothingQuality = "high"; c.drawImage(st.img[layer], 0, 0, o.width, o.height);
    if (marks) {
      Object.assign(icon, numbers ? { points: 1.3, cores: 1.9, line: 1.2, alpha: 1 } : { points: 2.1, cores: 2.7, line: 2, alpha: 1 }); st.on = null;
      Object.keys(KINDS).forEach(k => st.show[k] = ["ending", "bifurcation", "crossover", "core", "delta"].includes(k));
      const bad = st.bad, all = st.report.minutiae; st.report.minutiae = visible(); st.bad = new Set();
      const f = (x, y) => [(x + .5) * z, (y + .5) * z]; paint(c, f);
      if (numbers) for (const m of st.report.minutiae) { const [x, y] = f(m.view.x, m.view.y); label(c, m.id, x - 19 * Math.cos(m.view.a), y - 19 * Math.sin(m.view.a), "#16202b", 17); }
      st.report.minutiae = all; st.bad = bad; Object.assign(icon, keep.icon); st.show = keep.show; st.on = keep.on;
    }
    return o.toDataURL("image/png");
  }
  function legend(kinds) { const d = el("div", null, "legend"); kinds.forEach(k => { const s = el("span"), cv = el("canvas"), i = el("img"); cv.width = cv.height = 44; const c = cv.getContext("2d"); c.scale(2, 2); glyph(c, k, 11, 11, undefined, undefined, 1, PLAIN); i.src = cv.toDataURL(); i.alt = ""; s.append(i, KINDS[k][0]); d.append(s); }); return d; }

  function patternWords(p) {
    const base = p.name.startsWith("Loop, opening") ? `a loop that opens to the ${p.name.split(" ").pop()}` : { Whorl: "a whorl", Arch: "a plain arch", "Tented arch": "a tented arch", "Loop, side unclear": "a loop, although it is unclear which side it opens to" }[p.name];
    if (!base) return "The pattern type could not be determined.";
    return (p.confidence === "high" ? "This print shows " : p.confidence === "medium" ? "This print most likely shows " : "This print may show ") + base + ".";
  }
  function single() {
    const r = st.report, p = r.pattern, q = r.quality, m = visible(), s = r.singular_points, g = r.ridges, c = r.capture, mg = r.merged, strong = m.filter(k => k.confidence >= .85).length, count = k => m.filter(x => x.type === k).length;
    const about = $("#about").hidden ? "" : $("#about").textContent, side = sideText(), other = (p.chances || []).slice(1).filter(k => k.chance >= .05), who = fingerName();
    fileName = r.file.filename.replace(/\.[^.]*$/, ""); paper.replaceChildren();
    add(paper, H(1, $("#rp-title").value || "Fingerprint report"), P([who && cap(who), mg ? `${mg.used} images combined, main image ${r.images.find(k => k.index === mg.main)?.name}` : r.file.filename, today()].filter(Boolean).join("  |  "), "meta"));
    const trust = { good: "The image is clear, so most of this can be relied on.", fair: "The image quality is fair, so treat single points with some care.", poor: "The image quality is poor, so treat everything here as uncertain." }[q.rating];
    add(paper, P([patternWords(p), side, `${n(m.length, "distinctive ridge point")} ${m.length === 1 ? "was" : "were"} found, ${strong} of them with high certainty.`, mg && mg.area_gain >= .02 ? `Combining images showed ${pct(mg.area_gain)} more of the finger than the main image alone.` : "", trust].filter(Boolean).join(" "), "lead"));
    const notes = $("#rp-notes").value.trim(); if (notes) add(paper, P(notes, "notes"));
    const kinds = ["ending", "bifurcation", "crossover"].filter(count).concat(s.cores.length ? "core" : [], s.deltas.length ? "delta" : []);
    const fig = figure(picture("original", true), "", ""); add(fig, add(el("figcaption"), legend(kinds)));
    const dl = el("dl"), row = (k, v, small) => { const d = el("dd", v); if (small) d.append(el("small", small)); dl.append(el("dt", k), d); };
    row("Pattern", p.name + (p.subtype ? `: ${p.subtype.toLowerCase()}` : ""), `Certainty: ${p.confidence}` + (p.loop_side ? `. ${cap(p.loop_side)} loop` : ""));
    if (other.length) row("Could also be", other.map(k => `${k.name} (${pct(k.chance)})`).join(", "));
    row("Ridge points", String(m.length), `${n(count("ending"), "ridge ending")}, ${n(count("bifurcation"), "split")}` + (count("crossover") ? `, ${n(count("crossover"), "crossover")}` : ""));
    row("Cores and deltas", `${n(s.cores.length, "core")}, ${n(s.deltas.length, "delta")}`, s.core_to_delta_ridge_counts.length ? "Core to delta: " + list(s.core_to_delta_ridge_counts.map(k => n(k.ridges, "ridge"))) : "");
    row("Image quality", `${cap(q.rating)}, ${q.overall} of 100`);
    row("Area visible", `About ${c.usable_area_mm2} mm²`, c.scale_known ? "" : `Estimate. Likely ${c.usable_area_range_mm2 ? c.usable_area_range_mm2.join(" to ") + " mm²" : "off by a third or more"}`);
    add(paper, add(el("div", null, "front"), fig, dl));

    add(paper, H(2, "The pattern"), about ? P(about) : null, P(p.reason + (p.subtype_reason ? " " + p.subtype_reason : "") + (p.subtype ? " The subtype is a best guess." : "")));
    if ((p.chances || []).length > 1) add(paper, add(el("div", null, "keep"), H(3, "How likely each pattern is"), chanceTable(p.chances)));

    const qt = el("table"); q.checks.forEach(k => { const tr = el("tr"), th = el("th", k.name); th.scope = "row"; tr.append(th, el("td", cap(k.status), k.status), el("td", k.note)); qt.append(tr); });
    add(paper, add(el("div", null, "keep"), H(2, "Image quality"), qt));
    add(paper, add(el("div", null, "pair2 keep"), figure(picture("enhanced"), "Cleaned-up ridges. Noise is removed and small gaps are closed."), figure(st.layers.clarity, "How far each area can be trusted. Yellow is clear and dark purple is unreadable.")));

    const parts = ["spur", "bridge", "island", "dot", "enclosure"].map(k => [r.structures.filter(x => x.kind === k).length, k]).filter(k => k[0]).map(([a, k]) => n(a, k));
    add(paper, add(el("div", null, "keep"), H(2, "Ridge details"), facts([
      ["Distance between ridges", `${g.spacing_px} pixels` + (g.spacing_mm ? `, or ${g.spacing_mm} mm` : "")], ["Ridge width", `${pct(g.width_share_of_spacing)} of that distance`], ["Ridges per 5 mm square", g.density_per_25mm2],
      ["Between the two cores", s.core_to_core_ridges == null ? null : n(s.core_to_core_ridges, "ridge")], ["Whorl tracing", p.tracing ? `${cap(p.tracing)}, ${n(p.tracing_ridges, "ridge")} from the right delta` : null],
      ["Small ridge shapes", parts.length ? cap(list(parts)) : "None"], ["Possible creases or scars", r.creases.count ? n(r.creases.count, "long pale line") : "None"],
      ...poreFacts(r.pores).map(([k, v]) => [k, v && cap(String(v))]), ["Tilt", c.tilt_deg === null ? null : `${Math.abs(c.tilt_deg)}° ${c.tilt_deg >= 0 ? "clockwise" : "counterclockwise"}` + (c.straightened_by_deg ? ", corrected here" : "")]])));

    if ($("#rp-traits").checked && r.traits) { const d = el("div", null, "traitsec"); d.append(H(2, "Study estimates"), P("These are weak statistical hints about groups of people, not facts about this person.")); const box = el("div"); showTraits(box, true); d.append(box); add(paper, d); }
    if (mg) { const t = el("table"), hr = el("tr"); ["Image", "Role", "New area", "Quality"].forEach(k => hr.append(el("th", k))); t.append(hr);
      r.images.forEach(k => { const tr = el("tr"); [`${k.index + 1}. ${k.name}`, STATE[k.state], k.new_area >= .005 ? pct(k.new_area) : "", k.quality ?? ""].forEach(v => tr.append(el("td", String(v)))); t.append(tr); });
      add(paper, add(el("div", null, "keep"), H(2, "Images combined"), P(`${m.filter(k => k.seen_in?.length > 1).length} of the ${m.length} points were seen in two or more images.`), t)); }

    const hidden = r.minutiae.filter(k => k.confidence < st.min && !st.bad.has(k.id)).length, mine = m.filter(k => k.manual).length, moved = m.filter(k => k.moved || k.retyped).length, ul = el("ul");
    [...r.warnings, "The points were found automatically. Some may be false and some may be missing.", hidden ? `${n(hidden, "point")} rated below ${pct(st.min)} ${hidden === 1 ? "is" : "are"} left out.` : null, st.bad.size ? `${n(st.bad.size, "point")} ${st.bad.size === 1 ? "was" : "were"} marked as wrong by hand and left out.` : null,
      mine ? `${n(mine, "point")} ${mine === 1 ? "was" : "were"} added by hand.` : null, moved ? `${n(moved, "point")} ${moved === 1 ? "was" : "were"} moved or changed by hand.` : null, c.ppi_source.startsWith("estimated") ? "Sizes in millimeters are estimates that assume average adult ridge spacing." : null,
      "This report is for learning and experiments. It is not evidence and does not identify anyone."].filter(Boolean).forEach(t => ul.append(el("li", t)));
    add(paper, add(el("div", null, "keep"), H(2, "What to keep in mind"), ul));

    if ($("#rp-words").checked) add(paper, add(el("div", null, "keep"), H(2, "Words used in this report"), facts([["Core", "The center, where ridges turn back on themselves."], ["Delta", "A place where ridges from three directions meet."], ["Ridge ending", "A point where a ridge stops."], ["Split", "A point where one ridge becomes two. Also called a bifurcation."],
      ["Rating", "The estimated chance that a point is real."], ["Ridge count", "How many ridges a straight line between two places crosses."], p.loop_side ? ["Ulnar, radial", "An ulnar loop opens towards the little finger and a radial loop towards the thumb."] : ["", null], r.pores ? ["Open pore", "A sweat pore that runs into the valley beside its ridge."] : ["", null]])));

    if ($("#rp-points").checked && m.length) {
      const L = [...m].sort((a, b) => a.id - b.id), pages = [];
      for (let i = 0; i < L.length; i += 84) {                     /* each page of the list reads down the left column, then the right */
        const page = L.slice(i, i + 84), half = Math.ceil(page.length / 2), cols = el("div", null, "cols keep");
        [page.slice(0, half), page.slice(half)].forEach(part => { if (!part.length) return; const t = el("table", null, "pts"), hd = el("thead"), tr = el("tr"), tb = el("tbody"); ["No.", "Type", "X", "Y", "Angle", "Rating", "To core"].forEach(k => tr.append(el("th", k))); hd.append(tr); t.append(hd, tb);
          part.forEach(k => { const w = el("tr"); [k.id, { ending: "Ending", bifurcation: "Split", crossover: "Crossover" }[k.type], Math.round(k.x), Math.round(k.y), k.angle_deg + "°", k.manual ? "By hand" : pct(k.confidence), k.core_ridge_count ?? "–"].forEach(v => w.append(el("td", String(v)))); tb.append(w); }); cols.append(t); });
        pages.push(cols);
      }
      add(paper, H(2, "All points", "new"), P("The numbers match the list that follows.", "meta"), figure(picture("original", true, true), "", "numbered"),
        H(2, "List of points", "new"), P(`X and Y are pixels in the ${mg ? "combined picture" : "original image"}. “To core” is the number of ridges between the point and the nearest core.`, "meta"), ...pages);
    }
    if ($("#rp-file").checked) {
      const f = r.file, d = el("div", null, "keep"); add(d, H(2, mg ? "File details of the main image" : "File details"), facts([["File", f.filename], ["Format", `${f.format}, ${f.width_px} × ${f.height_px} pixels, ${f.bit_depth}-bit`], ["Size", `${(f.file_size_bytes / 1024).toFixed(0)} KB`], ["Resolution", `${c.ppi} ppi, ${c.ppi_source}`],
        ["Camera", [f.exif?.Make, f.exif?.Model].filter(Boolean).join(" ")], ["Taken", f.exif?.DateTimeOriginal || f.exif?.DateTime]]));
      [["SHA-512", f.hashes.sha512], ["BLAKE2b", f.hashes.blake2b]].forEach(([k, v]) => add(d, add(el("div", null, "keep"), H(3, k), el("code", v)))); add(paper, d);
    }
  }
  function comparison() {
    const j = st.compared, r = j.result; fileName = "comparison"; paper.replaceChildren();
    add(paper, H(1, $("#rp-title").value || "Fingerprint comparison"), P(`${j.a.file} and ${j.b.file}  |  ${today()}`, "meta"), P($("#verdict").textContent + ". " + r.explanation, "lead"));
    const notes = $("#rp-notes").value.trim(); if (notes) add(paper, P(notes, "notes"));
    add(paper, figure($("#pairs").toDataURL("image/png"), "Lines join points that match. Green points matched and gray ones did not.", "cmpfig"));
    const t = el("table"); [["", "First image", "Second image"], ["File", j.a.file, j.b.file], ["Pattern", j.a.pattern, j.b.pattern], ["Quality", `${j.a.quality} of 100`, `${j.b.quality} of 100`], ["Points in the shared area", r.overlap_a, r.overlap_b]].forEach((q, i) => { const tr = el("tr"); q.forEach((v, k) => tr.append(el(i === 0 || k === 0 ? "th" : "td", String(v)))); t.append(tr); });
    add(paper, add(el("div", null, "keep"), H(2, "The two images"), t), add(el("div", null, "keep"), H(2, "How the result was reached"), facts([["Points that match", r.matched], ["Point score", `${r.score} of 100`], ["Ridge agreement", pct(r.agreement)]]), P("Two checks are made. First, the ridge points of both prints are lined up. Then the ridges themselves are laid over each other. “Same finger” needs both to agree.")));
    const ul = el("ul"); [...new Set([...j.a.warnings, ...j.b.warnings]), "The result is a likelihood, not proof. The same finger can fail to match when the images are poor or show different areas.", "This report is for learning and experiments. It is not evidence and does not identify anyone."].forEach(k => ul.append(el("li", k)));
    add(paper, add(el("div", null, "keep"), H(2, "What to keep in mind"), ul));
  }
  function open(fn, title) { build = fn; back = document.activeElement; $("#rp-title").value = title; $("#rp-notes").value = ""; $$(".rp-one").forEach(q => q.hidden = fn !== single); dlg.hidden = false; document.body.classList.add("reporting"); fn(); dlg.scrollTop = 0; $("#rp-print").focus(); }
  function close() { dlg.hidden = true; document.body.classList.remove("reporting"); paper.replaceChildren(); back?.focus(); }
  $("#report-open").onclick = () => open(single, "Fingerprint report"); $("#cmp-report").onclick = () => open(comparison, "Fingerprint comparison");
  $("#rp-close").onclick = close; dlg.addEventListener("keydown", e => { if (e.key === "Escape") close(); if (e.key === "Tab") { const f = $$("button, input, textarea", $(".rbar")).filter(q => q.offsetParent), i = f.indexOf(document.activeElement); if (e.shiftKey ? i <= 0 : i === f.length - 1) { e.preventDefault(); f[e.shiftKey ? f.length - 1 : 0].focus(); } } });
  ["rp-title", "rp-notes"].forEach(k => $("#" + k).oninput = () => build()); ["rp-points", "rp-file", "rp-words", "rp-traits"].forEach(k => $("#" + k).onchange = () => build());
  $("#rp-print").onclick = async () => { await Promise.all($$("img", paper).map(i => i.decode().catch(() => {}))); title0 = document.title; document.title = `${fileName} - ${$("#rp-title").value || "report"}`; print(); document.title = title0; };
})();
