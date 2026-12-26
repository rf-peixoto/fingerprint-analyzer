"""Tests on synthetic fingerprints, so no real person's print is needed.

Run from the project folder:  pip install pytest && python -m pytest
"""
import io
import re
import os
import sys

import cv2
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import analyzer as az
import merge as mg
import scaleguess
import traits
from app import app

H, W = 480, 360


def poles(*pts):
    """Direction field from cores (+1) and deltas (-1)."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    return sum(s * .5 * np.arctan2(y - b, x - a) for a, b, s in pts)


def arch(height):
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    u = (x - W / 2) / 60
    return np.arctan(height * np.exp(-((y - 250) / 130) ** 2) * u * np.exp(-u * u / 2))


def swirl(turn):
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    return turn * np.exp(-(((x - 180) / 75) ** 2 + ((y - 210) / 75) ** 2) ** 2)


FIELDS = {
    "loop_left": lambda: poles((170, 200, 1), (260, 345, -1)),
    "loop_right": lambda: poles((190, 200, 1), (100, 345, -1)),
    "whorl": lambda: poles((180, 190, 1), (180, 250, 1), (80, 360, -1), (280, 360, -1)),
    "arch_low": lambda: arch(.7), "arch_middle": lambda: arch(1.2), "arch_high": lambda: arch(2.0),
    "tented": lambda: poles((180, 205, 1), (181, 290, -1)),
    "double_loop": lambda: poles((200, 165, 1), (160, 255, 1), (70, 310, -1), (290, 330, -1)) + swirl(1.25),
    "double_loop_mirrored": lambda: poles((200, 165, 1), (160, 255, 1), (70, 310, -1), (290, 330, -1)) + swirl(-1.25),
    "accidental": lambda: poles((130, 170, 1), (130, 215, 1), (230, 255, 1), (60, 320, -1), (180, 300, -1), (290, 340, -1)),
}


def synth(kind, seed=0):
    """Grow ridges from noise along a chosen direction field."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    th = FIELDS[kind]() % np.pi
    img = np.random.default_rng(seed).normal(0, 1, (H, W)).astype(np.float32)
    full = np.ones((H, W), bool)
    for _ in range(9):
        img = az.gabor(img, th, np.full((H, W), 9., np.float32), full)
        img = np.tanh(img / img.std() * 1.5)
    inside = ((x - W / 2) / 150) ** 2 + ((y - H / 2) / 215) ** 2 < 1
    return np.where(inside, 135 - 95 * img, 235).astype(np.uint8)


def png(a):
    return cv2.imencode(".png", a)[1].tobytes()


def turn(a, deg):
    M = cv2.getRotationMatrix2D((W / 2, H / 2), deg, 1)
    M[:, 2] += (600 - W) / 2, (600 - H) / 2
    return cv2.warpAffine(a, M, (600, 600), flags=cv2.INTER_CUBIC, borderValue=235)


@pytest.mark.parametrize("kind,name", [("loop_left", "Loop, opening left"), ("loop_right", "Loop, opening right"), ("whorl", "Whorl"),
                                       ("arch_low", "Arch"), ("arch_middle", "Arch"), ("arch_high", "Arch"), ("tented", "Tented arch")])
@pytest.mark.parametrize("deg", [0, 25, 90, 180])
def test_pattern_at_any_angle(kind, name, deg):
    assert az.analyse(png(turn(synth(kind), deg))).report["pattern"]["name"] == name


@pytest.mark.parametrize("kind,sub", [("whorl", "Plain whorl"), ("double_loop", "Double loop"),
                                      ("double_loop_mirrored", "Double loop"), ("accidental", "Accidental whorl")])
def test_whorl_subtypes(kind, sub):
    assert az.analyse(png(synth(kind))).report["pattern"]["subtype"] == sub


def test_chances_add_up_and_name_the_winner():
    p = az.analyse(png(synth("loop_left"))).report["pattern"]
    assert p["chances"][0]["name"] == p["name"] and .85 < sum(c["chance"] for c in p["chances"]) <= 1.03


def damaged():
    g, r = synth("loop_left"), np.random.default_rng(5)
    f = g.astype(np.float32)
    return {
        "blur": cv2.GaussianBlur(g, (0, 0), 1.4),
        "noise": np.clip(f + r.normal(0, 30, g.shape), 0, 255).astype(np.uint8),
        "low contrast": (f * .15 + 100).astype(np.uint8),
        "uneven light": (f * np.linspace(.35, 1, W)).astype(np.uint8),
        "inverted": 255 - g,
        "enlarged": cv2.resize(g, None, fx=2.6, fy=2.6, interpolation=cv2.INTER_CUBIC),
    }


@pytest.mark.parametrize("name", list(damaged()))
def test_damaged_images_keep_most_minutiae(name):
    ref = az.analyse(png(synth("loop_left"))).report
    got = az.analyse(png(damaged()[name])).report
    k = got["file"]["width_px"] / W
    a = np.array([[m["x"], m["y"]] for m in ref["minutiae"]])
    b = np.array([[m["x"] / k, m["y"] / k] for m in got["minutiae"]])
    d = np.hypot(*(a[:, None] - b[None]).transpose(2, 0, 1)).min(1)
    assert got["pattern"]["name"] == ref["pattern"]["name"]
    assert (d < 9).mean() > .65
    assert got["capture"]["ridge_color"] == ("light" if name == "inverted" else "dark")


def test_blank_and_noise_are_refused():
    noise = np.random.default_rng(1).integers(0, 255, (400, 400)).astype(np.uint8)
    text = np.full((400, 500), 255, np.uint8)
    for i in range(12):
        cv2.putText(text, "The quick brown fox jumps", (10, 30 + i * 30), 0, .9, 0, 2)
    for img in (np.full((300, 300), 200, np.uint8), noise, text, np.tile(np.arange(256, dtype=np.uint8), (256, 1))):
        try:
            assert az.analyse(png(img)).report["warnings"]
        except az.AnalysisError:
            pass


def test_file_details_and_ratings():
    import hashlib
    from PIL import Image
    b, ex = io.BytesIO(), Image.Exif()
    ex[0x010F] = "TestCam"
    ex.get_ifd(0x8825).update({1: "N", 2: (10.0, 30.0, 0.0), 3: "W", 4: (20.0, 0.0, 0.0)})
    Image.fromarray(synth("whorl")).save(b, "JPEG", quality=80, exif=ex, dpi=(500, 500))
    data = b.getvalue()
    r = az.analyse(data, "x.jpg").report
    f = r["file"]
    assert f["hashes"]["sha512"] == hashlib.sha512(data).hexdigest() and "sha256" not in str(f)
    assert f["hashes"]["blake2b"] == hashlib.blake2b(data).hexdigest()
    assert f["gps"] == [10.5, -20.0] and f["exif"]["Make"] == "TestCam" and abs(f["jpeg_quality_estimate"] - 80) <= 2
    assert all(.35 <= m["confidence"] <= 1 for m in r["minutiae"])


def test_faded_area_gets_lower_ratings():
    g = synth("loop_left").astype(np.float32)
    dots = cv2.GaussianBlur(np.random.default_rng(3).normal(0, 1, g.shape).astype(np.float32), (0, 0), 2.5)
    low = np.where(dots > dots.std() * .3, g, 235)
    g[300:] = low[300:]
    m = az.analyse(png(g.astype(np.uint8)), straighten=False).report["minutiae"]
    top = [q["confidence"] for q in m if q["y"] < 280]
    bottom = [q["confidence"] for q in m if q["y"] > 310]
    assert np.mean(top) > (np.mean(bottom) if bottom else 0) + .1


def test_comparison():
    a, b, c = (az.analyse(png(i)).features for i in (synth("whorl", 1), turn(synth("whorl", 1), 20), synth("whorl", 2)))
    assert az.compare(a, b)["score"] > 50
    assert az.compare(a, c)["score"] < 50


def part(img, x0, x1, deg, seed):
    """One sideways placement of the finger: a slice of it, turned, with its own grain."""
    a = np.full_like(img, 235)
    a[:, x0:x1] = img[:, x0:x1]
    a = turn(a, deg).astype(np.float32) + np.random.default_rng(seed).normal(0, 6, (600, 600))
    return az.analyse(png(np.clip(a, 0, 255).astype(np.uint8)))


def test_merging_extends_the_print_and_rejects_another_finger():
    f = synth("whorl", 1)
    L, R, other = part(f, 0, 235, 0, 1), part(f, 120, W, 9, 2), part(synth("whorl", 2), 40, 320, 0, 3)
    r = mg.merge([L, R, other], ["left", "right", "other"]).report
    state = {q["name"]: q["state"] for q in r["images"]}
    assert sorted([state["left"], state["right"]]) == ["added", "main"] and state["other"] == "left_out"
    assert r["merged"]["area_gain"] > .25
    whole = az.analyse(png(f)).report
    assert len(r["minutiae"]) > max(len(L.report["minutiae"]), len(R.report["minutiae"]))
    assert abs(len(r["minutiae"]) - len(whole["minutiae"])) < .35 * len(whole["minutiae"])
    ids = [m["id"] for m in r["minutiae"]]
    assert len(set(ids)) == len(ids) and all(q["id"] in ids for m in r["minutiae"] for q in m["neighbors"])
    twice = [m["confidence"] for m in r["minutiae"] if len(m["seen_in"]) == 2]
    missed = [m["confidence"] for m in r["minutiae"] if len(m["visible_in"]) > len(m["seen_in"])]
    assert twice and (not missed or np.mean(twice) > np.mean(missed))
    forced = mg.merge([L, R, other], ["left", "right", "other"], force={2}).report
    assert {q["name"]: q["state"] for q in forced["images"]}["other"] in ("forced", "left_out")


def test_votes_change_ratings_the_right_way():
    assert mg.rate(.8, 3, 3) > mg.rate(.8, 1, 1) > mg.rate(.8, 1, 3)


def test_view_positions_map_back_to_the_image():
    r = az.analyse(png(turn(synth("loop_left"), 25))).report
    V = np.array(r["frame"]["view_to_image"])
    for m in r["minutiae"]:
        x, y = V @ [m["view"]["x"], m["view"]["y"], 1]
        assert abs(x - m["x"]) < .2 and abs(y - m["y"]) < .2


def test_pores():
    g = synth("whorl", 1)
    assert az.analyse(png(g)).report["pores"] is None                    # too little detail
    big = cv2.resize(g, None, fx=2.6, fy=2.6, interpolation=cv2.INTER_CUBIC)
    assert az.analyse(png(big)).report["pores"]["count"] < 20            # none there, none invented
    ridge = (big < 120).astype(np.uint8)
    dist, lab = cv2.distanceTransformWithLabels(ridge, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    spot = {lab[y, x]: (x, y) for y, x in zip(*np.nonzero(ridge == 0))}
    y, x = np.nonzero(dist > 5.5)
    made = []
    for i in np.random.default_rng(0).permutation(len(y)):
        if all((y[i] - b) ** 2 + (x[i] - a) ** 2 > 400 for a, b, _ in made):
            is_open = len(made) % 2 == 0
            a, b = int(x[i]), int(y[i])
            cv2.circle(big, (a, b), 3, 215, -1)
            if is_open:
                u, v = spot[lab[b, a]]
                cv2.line(big, (a, b), (int(u + (u - a) * .35), int(v + (v - b) * .35)), 215, 3)
            made.append((a, b, is_open))
        if len(made) == 300:
            break
    # a little sensor noise, because the edge of a print on a perfectly flat background is skipped
    big = cv2.GaussianBlur(big, (0, 0), .8) + np.random.default_rng(1).normal(0, 6, big.shape)
    r = az.analyse(png(np.clip(big, 0, 255).astype(np.uint8))).report
    p, V = r["pores"], np.array(r["frame"]["view_to_image"])
    q = np.array(p["view"])
    at = np.c_[q[:, :2], np.ones(len(q))] @ V.T
    m = np.array(made)
    d = np.hypot(m[:, None, 0] - at[None, :, 0], m[:, None, 1] - at[None, :, 1])
    hit, near = d.min(1) < 6, d.argmin(1)
    closed = m[:, 2] == 0
    assert hit[closed].mean() > .9 and (d.min(0) < 6).mean() > .9
    assert q[near[hit & closed], 2].mean() < .1 and q[near[hit & ~closed], 2].mean() > .8
    assert 3 < p["size"] * r["ridges"]["spacing_px"] < 9 and p["size_um"] and p["gap_um"]


def test_estimates_need_a_real_scale():
    g = png(synth("whorl"))
    r = az.analyse(g).report
    assert r["traits"]["sex"]["status"] == r["traits"]["age"]["status"] == "needs_scale"
    lo, hi = r["capture"]["usable_area_range_mm2"]
    assert lo < r["capture"]["usable_area_mm2"] < hi and r["capture"]["scale_guess"]["scanner"]["ppi"] == 500
    r = az.analyse(g, ppi=500).report
    x = r["traits"]["sex"]
    assert x["status"] == "ok" and abs(x["female"] + x["male"] - 1) < .011 and .5 < x["best_accuracy"] < .75
    assert r["traits"]["age"]["if_child"] is None and r["capture"]["usable_area_range_mm2"][0] == r["capture"]["usable_area_mm2"]
    assert az.analyse(g, ppi=1000).report["traits"]["sex"]["status"] == "out_of_range"      # ridges far too fine


def test_estimates_follow_the_published_direction():
    assert traits.sex_hint(19)["female"] > .6 > .4 > traits.sex_hint(11)["female"]
    child = traits.age_hint(.30)["if_child"]
    assert abs(child["years"] - (614 * .30 - 112) / 12) < .1 and child["low"] < child["years"] < child["high"]
    for p in ("Whorl", "Loop, opening left", "Arch", "Tented arch", "Undetermined"):
        h = traits.health_notes(p)
        assert h["notes"] and "says nothing about the health of the person" in h["caution"]


def test_scale_from_camera_data():
    from PIL import Image
    b, ex = io.BytesIO(), Image.Exif()
    big = cv2.resize(synth("whorl"), None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)     # 18 px ridges
    ex.get_ifd(0x8769).update({0x9206: 0.05, 0xA405: 90})
    Image.fromarray(big).save(b, "JPEG", exif=ex)
    c = az.analyse(b.getvalue()).report["capture"]
    want = np.hypot(W * 2, H * 2) / (43.27 * 50 / 90) * 25.4
    assert "camera" in c["ppi_source"] and abs(c["ppi"] - want) < 2 and not c["scale_known"]


def cues(ppi=500, mm=.5, **k):
    f = ppi / 25.4
    return dict(dict(spacing_px=mm * f, width_px=14 * f, height_px=23 * f, diagonal_px=30 * f, cut=dict(sides=False, ends=False),
                     stretch=[-.111, .014], camera=False, focal_35mm=None), **k)


def test_scale_guess_follows_size_and_hints():
    for ppi in (90, 500, 1300):
        g = scaleguess.guess(cues(ppi))
        assert g["low"] < ppi < g["high"] and abs(g["ppi"] / ppi - 1) < .15
    child, man = (scaleguess.guess(cues(), h) for h in (dict(age="child"), dict(sex="male", age="adult")))
    woman = scaleguess.guess(cues(), dict(sex="female", age="adult"))
    assert child["ppi"] > woman["ppi"] > man["ppi"]                               # finer ridges mean more pixels per inch
    plain, flat = scaleguess.guess(cues()), scaleguess.guess(cues(), dict(kind="flat"))
    assert flat["within"] <= plain["within"] and any(u["name"] == "Size of the print" and "ppi" in u for u in flat["used"])
    part = scaleguess.guess(cues(cut=dict(sides=True, ends=False)), dict(kind="flat"))
    assert part["ppi"] == plain["ppi"]                                            # a print that is cut off says nothing about size
    assert scaleguess.guess(cues(), dict(age="nonsense", sex="x"))["ppi"] == plain["ppi"]


def test_scale_guess_from_a_photo():
    level = scaleguess.guess(cues(camera=True, focal_35mm=26, diagonal_px=5000))
    tilted = scaleguess.guess(cues(camera=True, stretch=[.35, .014]))
    assert "scanner" not in level and level["distance_cm"][0] < level["distance_cm"][1]
    assert "none" in next(u for u in level["used"] if u["name"] == "Camera tilt")["text"]
    assert "corrected" in next(u for u in tilted["used"] if u["name"] == "Camera tilt")["text"] and tilted["ppi"] > level["ppi"]
    assert scaleguess.tilt([-.111, .014])[0] == 0


def test_guess_route_and_estimated_analysis():
    c = app.test_client()
    img = png(synth("whorl"))
    r = c.post("/api/analyze", data={"image": (io.BytesIO(img), "a.png"), "straighten": "1"}).get_json()["report"]
    g = c.post("/api/guess-scale", json=dict(cues=r["capture"]["scale_cues"], hints=dict(sex="male")))
    assert g.status_code == 200 and g.get_json()["low"] < g.get_json()["ppi"] < g.get_json()["high"]
    for bad in (None, {}, dict(cues={}), dict(cues={**r["capture"]["scale_cues"], "spacing_px": "x"}), dict(cues={**r["capture"]["scale_cues"], "width_px": -1})):
        assert c.post("/api/guess-scale", json=bad).status_code == 400
    form = lambda **k: {"image": (io.BytesIO(img), "a.png"), "straighten": "1", **k}
    q = c.post("/api/analyze", data=form(ppi="520", ppi_low="400", ppi_high="650")).get_json()["report"]
    lo, hi = q["capture"]["usable_area_range_mm2"]
    assert not q["capture"]["scale_known"] and "hints" in q["capture"]["ppi_source"] and lo < q["capture"]["usable_area_mm2"] < hi
    assert q["traits"]["sex"]["status"] == q["traits"]["age"]["status"] == "needs_scale"       # a guess must not feed these
    assert c.post("/api/analyze", data=form(ppi="520", ppi_low="600", ppi_high="650")).status_code == 422
    two = c.post("/api/analyze", data={"image": [(io.BytesIO(img), "a.png"), (io.BytesIO(png(synth("whorl", noise=12) if "noise" in synth.__code__.co_varnames else synth("whorl"))), "b.png")],
                                       "straighten": "1", "ppi": "520", "ppi_low": "400", "ppi_high": "650"}).get_json()["report"]
    assert not two["capture"]["scale_known"] and "hints" in two["capture"]["ppi_source"] and two["capture"]["ppi"] == 520


def test_page_has_every_control_the_scripts_use():
    c = app.test_client()
    page = c.get("/").get_data(as_text=True)
    for f in ("app.js", "report.js", "scale.js", "recent.js", "guess.js", "finger3d.js"):
        js = c.get("/static/" + f).get_data(as_text=True)
        assert f in page
        missing = {k for k in re.findall(r'\$\("#([a-z0-9-]+)"\)', js) if f'id="{k}"' not in page} - {"opts"}
        assert not missing, (f, missing)
    assert c.get("/static/mesh-worker.js").status_code == c.get("/static/preview.png").status_code == 200
    assert '<option value="5">5× real size</option>' in page


def test_background_job():
    import time
    c = app.test_client()
    f = synth("whorl", 1)
    img = lambda a, b: (io.BytesIO(png(np.where((np.arange(W) >= a) & (np.arange(W) < b), f, 235).astype(np.uint8))), f"{a}.png")
    r = c.post("/api/jobs/analyze", data=dict(image=[img(0, 235), img(120, W), (io.BytesIO(b"junk"), "junk.png")], straighten="1"))
    assert r.status_code == 202
    for _ in range(300):
        j = c.get("/api/jobs/" + r.json["job"]).json
        if j["state"] != "working":
            break
        time.sleep(.2)
    assert j["state"] == "done", j["error"]
    im = j["result"]["report"]["images"]
    assert [q["index"] for q in im] == [0, 1, 2] and im[2]["state"] == "failed" and "coverage" in j["result"]["layers"]
    assert c.get("/api/jobs/" + r.json["job"]).status_code == 404
    assert c.get("/api/jobs/nope").status_code == 404 and c.post("/api/forget").status_code == 200


def test_web():
    c = app.test_client()
    assert c.get("/").status_code == 200
    f = lambda k=1: (io.BytesIO(png(synth("whorl", k))), "a.png")
    r = c.post("/api/analyze", data=dict(image=f(), straighten="1"))
    assert r.status_code == 200 and r.json["report"]["minutiae"] and "skeleton" in r.json["layers"]
    r = c.post("/api/compare", data=dict(image_a=f(), image_b=f(), straighten="1"))
    assert r.json["result"]["verdict"] == "similar"
    for bad in (dict(), dict(image=(io.BytesIO(b"nope"), "x.png")), dict(image=f(), ppi="abc")):
        r = c.post("/api/analyze", data=bad)
        assert r.status_code == 422 and r.json["error"]
