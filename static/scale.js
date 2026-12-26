"use strict";
/* Measure something of known length on the whole picture to get its real scale. */
(() => {
  const box = $("#scale"), cv = $("#sc-canvas"), c = cv.getContext("2d"); let pts = [], held = -1, back = null;
  const mm = () => parseFloat($("#sc-mm").value.replace(",", ".")), len = () => Math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]) / st.report.source_scale;
  function draw() {
    const im = st.img.source; cv.width = im.width; cv.height = im.height; c.drawImage(im, 0, 0); const u = Math.max(1, im.width / 700);
    if (pts.length === 2) for (const [w, col] of [[6, "#fff"], [3, "#c25a00"]]) { c.lineWidth = w * u; c.strokeStyle = col; c.beginPath(); c.moveTo(...pts[0]); c.lineTo(...pts[1]); c.stroke(); }
    for (const p of pts) for (const [w, col] of [[6, "#fff"], [3, "#c25a00"]]) { c.lineWidth = w * u; c.strokeStyle = col; c.beginPath(); c.arc(...p, 8 * u, 0, 7); c.stroke(); }
    const v = mm(), ok = pts.length === 2 && len() > 5 && v > 0 && v < 1000, ppi = ok ? len() / v * 25.4 : 0, fine = ppi >= 50 && ppi <= 5000, gap = ok ? st.report.ridges.spacing_px / ppi * 25.4 : 0;
    $("#sc-apply").disabled = !fine; $("#sc-apply").dataset.ppi = ppi;
    $("#sc-out").textContent = pts.length < 2 ? (pts.length ? "Now click the other end." : "Click the first end.") : !ok ? "Enter the length you marked." : !fine ? "That gives an impossible scale. Check the length." :
      `This gives ${Math.round(ppi)} pixels per inch, with ridges ${gap.toFixed(2)} mm apart. ` + (gap < .25 || gap > .75 ? "That is unusual for a finger, so check the marks and the length." : "That is normal for a finger.");
  }
  const at = e => { const b = cv.getBoundingClientRect(); return [(e.clientX - b.left) * cv.width / b.width, (e.clientY - b.top) * cv.height / b.height]; };
  cv.onpointerdown = e => { const p = at(e), r = 18 * cv.width / cv.getBoundingClientRect().width; held = pts.findIndex(q => Math.hypot(q[0] - p[0], q[1] - p[1]) < r); if (held < 0) { if (pts.length === 2) pts = []; pts.push(p); held = pts.length - 1; } cv.setPointerCapture(e.pointerId); draw(); };
  cv.onpointermove = e => { if (held >= 0) { pts[held] = at(e); draw(); } }; cv.onpointerup = cv.onpointercancel = () => held = -1;
  $("#sc-mm").oninput = () => { $("#sc-what").value = ""; draw(); }; $("#sc-what").onchange = e => { if (e.target.value) $("#sc-mm").value = e.target.value; draw(); };
  const close = () => { box.hidden = true; document.body.classList.remove("sheeted"); back?.focus(); };
  $("#scale-open").onclick = () => { back = document.activeElement; pts = []; box.hidden = false; box.scrollTop = 0; draw(); cv.focus(); };
  $("#sc-close").onclick = close; box.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
  $("#sc-apply").onclick = e => { const v = +e.target.dataset.ppi; if (setPpi(v)) close(); };
})();
