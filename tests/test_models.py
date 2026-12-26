"""The 3D models must be closed, the right size, and carry the ridges. Needs Node.js 18 or newer; skipped without it."""
import json
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
import pytest

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
BASE = dict(shape="finger", detail=2, body="hollow", wall=1.6, width=17, relief=1, mirror=False)
MODELS = {
    "low": {**BASE, "detail": 0}, "hollow": BASE, "pad": {**BASE, "body": "pad"}, "solid": {**BASE, "body": "solid"},
    "steep": {**BASE, "relief": 5, "wall": 20}, "wide": {**BASE, "width": 34}, "mirrored": {**BASE, "mirror": True},
    "plaque": {**BASE, "shape": "plaque", "width": 60, "wall": 2}, "plain": {**BASE, "shape": "plaque", "width": 60, "wall": 2, "relief": 0},
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("models")
    h, w = 300, 220
    y, x = np.mgrid[:h, :w]
    wave = 127 + 127 * np.cos(2 * np.pi * np.hypot(x - 80, y - 140) / 9)              # rings, off center to the left
    inside = ((x - w / 2) / 95) ** 2 + ((y - h / 2) / 135) ** 2 < 1
    np.where(inside, np.minimum(wave, 249), 255).astype(np.uint8).tofile(d / "px")
    (d / "q.json").write_text(json.dumps(dict(pixels=str(d / "px"), w=w, h=h, box=[15, 15, 205, 285], models=MODELS)))
    r = subprocess.run(["node", str(Path(__file__).with_name("run_worker.js")), str(d / "q.json"), str(d)], capture_output=True, text=True, timeout=180)
    assert r.returncode == 0, r.stderr
    return d, json.loads(r.stdout)


def stl(path):
    b = np.fromfile(path, np.uint8)
    n = int(b[80:84].view("<u4")[0])
    assert len(b) == 84 + 50 * n
    return b[84:].reshape(n, 50)[:, 12:48].copy().view("<f4").reshape(-1, 3, 3).astype(float)


def closed(tri, n):
    e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]).astype(np.int64)
    one, other = np.sort(e[:, 0] * n + e[:, 1]), np.sort(e[:, 1] * n + e[:, 0])
    return len(np.unique(one)) == len(one) and np.array_equal(one, other)             # every edge has exactly one partner


@pytest.mark.parametrize("name", MODELS)
def test_model_is_closed_and_sized(built, name):
    d, facts = built
    t = stl(d / f"{name}.stl")
    ids = np.unique(t.reshape(-1, 3).round(4), axis=0, return_inverse=True)[1].reshape(-1, 3)
    assert closed(ids, ids.max() + 1)
    volume = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6000
    assert volume == pytest.approx(facts[name]["cm3"], rel=.01) and volume > 0
    size = np.ptp(t.reshape(-1, 3), axis=0)
    assert name == "pad" or abs(size[0] - MODELS[name]["width"]) < .06 * MODELS[name]["width"]
    assert np.abs(t.reshape(-1, 3).min(0)).max() < 1e-3
    with zipfile.ZipFile(d / f"{name}.3mf") as z:
        assert z.testzip() is None and {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= set(z.namelist())
        root = ET.fromstring(z.read("3D/3dmodel.model"))
    ns = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
    v, f = root.findall(f".//{ns}vertex"), np.array([[int(q.get(k)) for k in ("v1", "v2", "v3")] for q in root.iter(f"{ns}triangle")])
    assert root.get("unit") == "millimeter" and len(f) == len(t) and closed(f, len(v)) and f.max() < len(v)


def test_material_and_limits(built):
    f = built[1]
    assert f["pad"]["cm3"] < f["hollow"]["cm3"] < f["solid"]["cm3"] and .4 < f["hollow"]["saved"] < .7
    assert f["steep"]["wall"] < 3 and f["steep"]["height"] == pytest.approx(5 * f["hollow"]["height"])    # too thick a wall is reduced
    assert f["hollow"]["height"] == pytest.approx(.1) and f["wide"]["height"] == pytest.approx(.2)
    assert f["low"]["triangles"] < 500


def test_relief_and_direction(built):
    d = built[0]
    a, b, flat = (stl(d / f"{n}.stl").reshape(-1, 3) for n in ("hollow", "mirrored", "plain"))
    assert np.ptp(flat[:, 2]) == pytest.approx(2, abs=1e-3)
    assert 2.2 < np.ptp(stl(d / "plaque.stl").reshape(-1, 3)[:, 2]) < 3
    side = lambda v: {tuple(q) for q in v.round(2)}
    turned = a * [-1, 1, 1] + [a[:, 0].max(), 0, 0]
    assert len(side(turned) & side(b)) > .5 * len(side(b)) > len(side(a) & side(b))
