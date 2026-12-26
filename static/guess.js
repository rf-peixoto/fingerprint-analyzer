"use strict";
/* "Guess the scale": sends what the analysis measured, plus the hints, and shows the estimate with its range. */
(() => {
  const box = $("#guessbox"), out = $("#guess-out"), use = $("#guess-use"), scan = $("#guess-scanner"), hints = $$("[data-hint]"); let now = null, asked = 0;
  const DIGIT = { Thumb: "thumb", "Index finger": "index", "Middle finger": "middle", "Ring finger": "ring", "Little finger": "little" };
  const size = (px, ppi) => px / ppi * 25.4;
  async function ask() {
    if (!box.open || !st.report) return; const me = ++asked, c = st.report.capture; now = null; use.disabled = true;
    if (!c.scale_cues) { out.replaceChildren(el("p", "This project was saved by an older version. Analyze the image again to guess its scale.")); return; }
    try {
      const r = await fetch("/api/guess-scale", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ cues: c.scale_cues, hints: Object.fromEntries(hints.map(h => [h.dataset.hint, h.value])) }) }), g = await r.json();
      if (me !== asked) return; if (!r.ok) throw new Error(g.error); now = g; show(g, c.scale_cues);
    } catch (e) { if (me === asked) out.replaceChildren(el("p", e instanceof TypeError ? "Could not reach the app. Check that it is still running." : e.message)); }
  }
  function show(g, q) {
    const can = st.files.length > 0, dl = el("dl"), add = (k, v) => dl.append(el("dt", k), el("dd", v)), mm = p => size(q.spacing_px, p).toFixed(2);
    add("Best guess", `${g.ppi} pixels per inch`); add("Likely between", `${g.low} and ${g.high}`); add("Ridges would be", `${mm(g.ppi)} mm apart`);
    if (!(q.cut.sides || q.cut.ends)) add("Print would be", `${size(q.width_px, g.ppi).toFixed(0)} × ${size(q.height_px, g.ppi).toFixed(0)} mm`);
    if (g.distance_cm) add("Camera distance", `about ${g.distance_cm[0]} to ${g.distance_cm[1]} cm, if the photo was not cropped`);
    const several = g.used.filter(u => u.ppi).length > 1; for (const u of g.used) if (u.text || several) add(u.name, u.text || `alone suggests ${u.ppi}, between ${u.low} and ${u.high}`);
    const src = el("p", "Sources: ", "src"); g.sources.forEach(([n, u], i) => { const a = el("a", n); a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer"; if (i) src.append("; "); src.append(a); });
    out.replaceChildren(dl, src); use.disabled = false; use.hidden = !can; scan.hidden = !g.scanner || !can;
    if (g.scanner) scan.textContent = `It is an unchanged ${g.scanner.ppi} ppi scan`;
    $("#guess-note").textContent = (g.scanner ? `Many scanners use ${g.scanner.ppi} ppi, which fits this print. Choose that only if you know the file came straight from a scanner and was never resized: it then counts as the real scale. ` : "") + "An estimate does not switch on the sex and age estimates, because it already assumes normal ridges.";
  }
  use.onclick = () => now && setPpi(now.ppi, [now.low, now.high]); scan.onclick = () => now?.scanner && setPpi(now.scanner.ppi);
  const finger = () => $("#hint-finger").hidden = $("[data-hint=kind]").value !== "flat";                      /* it only matters for the size of a flat press */
  hints.forEach(h => h.onchange = () => { finger(); ask(); }); box.addEventListener("toggle", ask);
  document.addEventListener("scale", () => { const f = st.report.finger || {}, h = $("[data-hint=finger]"); if (!h.value && DIGIT[f.digit]) h.value = DIGIT[f.digit]; finger(); ask(); });
})();
