"use strict";
/* Recent prints, kept in this browser only, and only when the person turns it on. */
(() => {
  const MOST = 8, on = () => { try { return localStorage.getItem("recent") === "on"; } catch { return false; } };
  let ready = null, timer = 0, shown = null, next = null, urls = [];
  const db = () => ready ||= new Promise((ok, no) => { const q = indexedDB.open("fingerprint-analyzer", 1); q.onupgradeneeded = () => q.result.createObjectStore("prints", { keyPath: "id" }); q.onsuccess = () => ok(q.result); q.onerror = () => { ready = null; no(q.error); }; });
  const run = async (mode, f) => { const t = (await db()).transaction("prints", mode), q = f(t.objectStore("prints")); return new Promise((ok, no) => { t.oncomplete = () => ok(q?.result); t.onerror = t.onabort = () => no(t.error); }); };
  const all = async () => (await run("readonly", s => s.getAll())).sort((a, b) => b.when - a.when);
  const note = t => { $("#recent-note").textContent = t; $("#recent-note").hidden = !t; };
  async function list() {
    const keep = on(); $("#keep").checked = keep; urls.forEach(u => URL.revokeObjectURL(u)); urls = []; let L = []; try { if (keep) L = await all(); } catch { return note("This browser does not allow the app to keep anything."); }
    $("#recent-clear").hidden = !L.length; note(!keep ? "Off. Turn this on to reopen prints without analyzing them again. Anyone who uses this browser could then see them." : L.length ? "" : "Prints you analyze will appear here.");
    $("#recents").replaceChildren(...L.map(q => {
      const li = el("li"), b = el("button"), im = el("img"), d = el("span"), x = el("button", "×", "quiet"); b.type = x.type = "button"; im.alt = ""; const u = URL.createObjectURL(q.thumb); urls.push(u); im.src = u;
      d.append(el("b", q.name), el("small", `${q.pattern}, ${new Date(q.when).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`)); b.append(im, d); b.onclick = () => { next = q.id; openProject(structuredClone(q.project)); };
      x.setAttribute("aria-label", `Delete ${q.name}`); x.title = "Delete"; x.onclick = async () => { await run("readwrite", s => s.delete(q.id)); list(); }; li.append(b, x); return li; }));
  }
  async function store() {
    if (!on() || !st.report) return; const r = st.report, id = shown ||= (r.images?.length > 1 ? r.images.map(q => q.file?.hashes?.sha512 || q.name).join() : r.file.hashes.sha512), o = el("canvas"), im = st.img.original, k = 160 / Math.max(im.width, im.height);
    o.width = im.width * k; o.height = im.height * k; o.getContext("2d").drawImage(im, 0, 0, o.width, o.height); const p = structuredClone(project()), thumb = await new Promise(ok => o.toBlob(ok));
    try { await run("readwrite", s => s.put({ id, name: r.file.filename, pattern: r.pattern.name, when: Date.now(), thumb, project: p })); const old = (await all()).slice(MOST); if (old.length) await run("readwrite", s => { old.forEach(q => s.delete(q.id)); }); } catch { /* storage full or blocked: the result itself is unaffected */ }
  }
  const later = ms => { clearTimeout(timer); timer = setTimeout(store, ms); };
  document.addEventListener("newprint", () => { shown = next; next = null; later(300); }); document.addEventListener("points", () => { if (st.undo.length || st.redo.length) later(1200); });
  $("#keep").onchange = async e => { try { localStorage.setItem("recent", e.target.checked ? "on" : "off"); } catch { /* handled by list() */ } if (!e.target.checked) await run("readwrite", s => s.clear()).catch(() => {}); list(); };
  $("#recent-clear").onclick = async () => { if (!confirm("Delete all recent prints from this browser?")) return; await run("readwrite", s => s.clear()); list(); };
  new MutationObserver(() => { if (!$("#home").hidden) list(); }).observe($("#home"), { attributes: true, attributeFilter: ["hidden"] }); list();
})();
