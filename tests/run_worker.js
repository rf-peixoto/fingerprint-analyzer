// Runs the 3D worker outside a browser: node run_worker.js <request.json> <output folder>
const fs = require("fs"), vm = require("vm"), path = require("path");
const q = JSON.parse(fs.readFileSync(process.argv[2])), out = [];
const ctx = vm.createContext({ postMessage: m => out.push(m), TextEncoder, Blob, Response, CompressionStream });
vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/mesh-worker.js"), "utf8"), ctx);
const send = async m => { await vm.runInContext("onmessage", ctx)({ data: m }); const r = out.pop(); if (r.error) throw new Error(r.error); return r; };
(async () => {
  await send({ art: { px: new Uint8Array(fs.readFileSync(q.pixels)), w: q.w, h: q.h, box: q.box } }); const facts = {};
  for (const [name, o] of Object.entries(q.models)) { facts[name] = (await send({ build: o })).model.facts; for (const f of ["stl", "3mf"]) fs.writeFileSync(path.join(process.argv[3], `${name}.${f}`), Buffer.from((await send({ file: f })).file)); }
  console.log(JSON.stringify(facts));
})().catch(e => { console.error(e); process.exit(1); });
