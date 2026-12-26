"""Join several images of the same finger into one larger, better-supported print.

Each image is analysed on its own first. Images are then attached one at a time
to the group, using the minutiae they share, a gentle stretch correction, and a
final check that the ridges themselves line up. Images that fail are left out.
"""
from __future__ import annotations

import math
from itertools import combinations

import cv2
import numpy as np

import scaleguess
from analyzer import (P, Prepared, Result, angdiff, blur, compare, disk, measure, same_finger)

GRID = 6                     # px between points of a warp map
JOIN = 45                    # comparison score that is enough on its own
MAYBE = 26                   # lower scores need the ridge check to agree


# ---------------------------------------------------------------- geometry: "where in the image is this spot?"
class Step:
    """Child image -> parent image: turn and shift, then a smooth local stretch."""

    def __init__(self, rot, t, src, dst):
        c, s = math.cos(rot), math.sin(rot)
        self.R, self.t, self.rot = np.array([[c, -s], [s, c]]), np.asarray(t, float), rot
        self.c = np.asarray(dst, float).reshape(-1, 2)
        res = self.c - (np.asarray(src, float).reshape(-1, 2) @ self.R.T + self.t)
        K = self._k(self.c)
        self.w = np.linalg.solve(K + .6 * np.eye(len(K)), res) if len(K) else np.zeros((0, 2))

    def _k(self, X):
        d2 = ((X[:, None] - self.c[None]) ** 2).sum(-1)
        return np.exp(-d2 / (2 * (9 * P) ** 2))

    def back(self, Y):
        """Parent position -> child position."""
        d = self._k(Y) @ self.w if len(self.c) else 0
        return (Y - d - self.t) @ self.R


def _sample(field, X, scale=1.0):
    X = np.asarray(X, np.float32) / scale
    n, w = len(X), 1024                                  # OpenCV limits the length of one row
    if not n:
        return np.zeros((0, 2), np.float32)
    X = np.vstack([X, np.repeat(X[-1:], -n % w, 0)])
    return cv2.remap(field, X[:, 0].reshape(-1, w), X[:, 1].reshape(-1, w), cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_REPLICATE).reshape(len(X), -1)[:n]


class Placed:
    """An image placed on the shared canvas through a dense canvas -> image map."""

    def __init__(self, cmap):
        self.map = cmap                                  # (H, W, 2) at full resolution

    def warp(self, a, border=0, nearest=False):
        return cv2.remap(a, self.map, None, cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_CONSTANT, borderValue=border)

    def forward(self, X):
        """Image positions -> canvas positions (the map run backwards), plus the local turn."""
        X = np.asarray(X, float).reshape(-1, 2)
        h, w = self.map.shape[:2]
        gy, gx = np.mgrid[0:h:16, 0:w:16]
        Y0 = np.c_[gx.ravel(), gy.ravel()].astype(float)
        V = self.map[gy.ravel(), gx.ravel()]
        J = np.linalg.lstsq(np.c_[V, np.ones(len(V))], Y0, rcond=None)[0]
        Y = np.c_[X, np.ones(len(X))] @ J
        for _ in range(8):
            Y = Y - (_sample(self.map, Y) - X) @ J[:2]
        return Y, math.atan2(J[0, 1] - J[1, 0], J[0, 0] + J[1, 1])


# ---------------------------------------------------------------- do the ridges line up?
def ridge_shift(a, b, both):
    """Small local shifts of b that best match ridge picture a, with the agreement reached.

    Returns (shift field in px, agreement map 0-1, mean agreement).
    """
    half = lambda v: cv2.resize(np.asarray(v, np.float32), None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    A, B, m = half(a * both), half(b * both), half(both)
    s, R = 1.7 * P / 2, 4
    ea = blur(A * A, s)
    best, dx, dy = np.full(A.shape, -1, np.float32), np.zeros(A.shape, np.float32), np.zeros(A.shape, np.float32)
    for j in range(-R, R + 1):
        for i in range(-R, R + 1):
            if i * i + j * j > R * R:
                continue
            Bs = cv2.warpAffine(B, np.float32([[1, 0, -i], [0, 1, -j]]), B.shape[::-1])     # b sampled at +(i, j)
            c = blur(A * Bs, s) / np.sqrt(ea * blur(Bs * Bs, s) + 1e-4) - .01 * math.hypot(i, j)
            up = c > best
            best = np.where(up, c, best)
            dx, dy = np.where(up, i, dx), np.where(up, j, dy)
    w = np.clip((best - .35) / .4, 0, 1) * m
    big = 2.2 * P / 2
    W = blur(w, big) + .02
    dx, dy = blur(dx * w, big) / W, blur(dy * w, big) / W
    size = (a.shape[1], a.shape[0])
    up = lambda v: cv2.resize(v, size, interpolation=cv2.INTER_LINEAR)
    core = m > .9
    mean = float(best[core].mean()) if core.sum() > 40 else 0.0
    return np.dstack([up(dx) * 2, up(dy) * 2]), np.clip(up(best), 0, 1) * both, mean


def _agreement(a, b, both):
    """Agreement after smoothing the shifts: high only if the alignment is truly consistent."""
    s = 1.7 * P
    a, b = a * both, b * both
    c = blur(a * b, s) / np.sqrt(blur(a * a, s) * blur(b * b, s) + 1e-4)
    inner = cv2.erode(both.astype(np.uint8), disk(P), borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0
    return np.clip(c, 0, 1), float(c[inner].mean()) if inner.sum() > 200 else 0.0


def _in_box(both, margin=20):
    """The part of the canvas worth computing on."""
    x, y, w, h = cv2.boundingRect(both.astype(np.uint8))
    return np.s_[max(y - margin, 0):y + h + margin, max(x - margin, 0):x + w + margin]


def _step(fa, fb, pairs):
    """First alignment of image a on image b, from matched point ids [(a, b), ...]."""
    pa = {i: p[:2] for i, p in zip(fa["ids"], fa["minutiae"])}
    pb = {i: p[:2] for i, p in zip(fb["ids"], fb["minutiae"])}
    src, dst = np.array([pa[i] for i, _ in pairs], float), np.array([pb[j] for _, j in pairs], float)
    u, v = src - src.mean(0), dst - dst.mean(0)
    rot = math.atan2((u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum(), (u * v).sum())
    c, s = math.cos(rot), math.sin(rot)
    return Step(rot, dst.mean(0) - np.array([[c, -s], [s, c]]) @ src.mean(0), src, dst)


def _refine(pl, target, picture, both):
    """Nudge a placed image so that its ridges sit on those of the target."""
    H, W = both.shape
    q = _in_box(both)
    s0, _, _ = ridge_shift(target[q], pl.warp(picture)[q], both[q])
    top, left = q[0].start, q[1].start                   # outside the box, continue its edge values
    shift = cv2.copyMakeBorder(s0, top, H - top - s0.shape[0], left, W - left - s0.shape[1], cv2.BORDER_REPLICATE)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    return Placed(cv2.remap(pl.map, xx + shift[..., 0], yy + shift[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE))


def ridge_check(fa, fb, pairs):
    """Lay print a over print b and see whether the ridges coincide. Returns (agreement, overlap)."""
    if len(pairs) < 3:
        return 0.0, 0.0
    a, b = fa["merge"], fb["merge"]
    H, W = b["mask"].shape
    yy, xx = np.mgrid[0:H + GRID:GRID, 0:W + GRID:GRID]
    X = _step(fa, fb, pairs).back(np.c_[xx.ravel(), yy.ravel()].astype(float)).reshape(xx.shape + (2,)).astype(np.float32)
    pl = Placed(cv2.warpAffine(X, np.float32([[GRID, 0, 0], [0, GRID, 0]]), (W, H), borderMode=cv2.BORDER_REPLICATE))
    for _ in range(3):
        both = (pl.warp(a["mask"].astype(np.uint8), nearest=True) > 0) & b["mask"]
        if both.sum() < (4 * P) ** 2:
            return 0.0, 0.0
        if _ < 2:
            pl = _refine(pl, b["e"], a["e"], both)
    q = _in_box(both)
    agreement = _agreement(b["e"][q], pl.warp(a["e"])[q], both[q])[1]
    return agreement, float(both.sum()) / min(a["mask"].sum(), b["mask"].sum())


# ---------------------------------------------------------------- merging
def merge(results: list[Result], names: list[str], force=(), pool=None, progress=lambda text: None) -> Result:
    """results: one per image. force: indexes to include even if the checks fail."""
    F = [r.features for r in results]
    Q = [r.report["quality"]["overall"] for r in results]
    pairs = list(combinations(range(len(F)), 2))
    progress("Finding points the images share")
    run = (pool.map if pool else map)
    comp = dict(zip(pairs, run(lambda p: compare(F[p[0]], F[p[1]]), pairs)))
    score = np.zeros((len(F), len(F)))
    for (i, j), c in comp.items():
        score[i, j] = score[j, i] = c["score"]
    # the main image is clear, and connected to as many others as possible
    links = (score >= JOIN).sum(1)
    ref = max(range(len(F)), key=lambda i: (links[i] > 0, Q[i] + 6 * min(links[i], 4)))

    maps, status = {}, [dict(state="left_out", reason="", score=0, agreement=None) for _ in F]
    H, W = F[ref]["mask"].shape
    pad = int(max(max(f["mask"].shape) for f in F) * .6)
    H, W = H + 2 * pad, W + 2 * pad
    gy, gx = np.mgrid[0:H + GRID:GRID, 0:W + GRID:GRID]
    canvas = np.c_[gx.ravel(), gy.ravel()].astype(float)

    def dense(X):
        a = X.reshape(gx.shape + (2,)).astype(np.float32)
        M = np.float32([[GRID, 0, 0], [0, GRID, 0]])
        return cv2.warpAffine(a, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    chain = {ref: lambda Y: Y - pad}
    maps[ref] = Placed(dense(chain[ref](canvas)))
    status[ref].update(state="main", reason="The clearest well-connected image.")
    total = dict(e=None)
    masks = {ref: maps[ref].warp(F[ref]["merge"]["mask"].astype(np.uint8), nearest=True) > 0}

    def add(k):
        m, pl = F[k]["merge"], maps[k]
        w = pl.warp(m["clarity"]) * np.clip(cv2.distanceTransform(masks[k].astype(np.uint8), cv2.DIST_L2, 5) / (2.5 * P), .02, 1)
        w = (w + .02) * masks[k]
        # match brightness so that the joins do not show
        g = m["g"].astype(np.float32)
        v = g[m["mask"]]
        g = np.clip((g - v.mean()) / (v.std() + 1) * 48 + 140, 0, 255)
        new = dict(e=pl.warp(m["e"]), n=pl.warp(m["n"]), sd=pl.warp(m["sd"]), g=pl.warp(g.astype(np.float32), 200))
        if total["e"] is None:
            total.update(new, w=w, best=w.copy())
            return
        both = masks[k] & (total["w"] > 0)
        same, _ = _agreement(total["e"], new["e"], both)
        # average where the ridges agree; otherwise keep whichever image is clearer there
        blend = blur(np.clip((same - .45) / .3, 0, 1), P * .5)
        win = blur((w > total["best"] * 1.15).astype(np.float32), P * .5)
        share = blend * w ** 2 / (w ** 2 + total["w"] ** 2 + 1e-6) + (1 - blend) * win
        share = np.where(total["w"] <= 0, 1.0, np.where(masks[k], share, 0.0)).astype(np.float32)
        for q in ("e", "n", "sd", "g"):
            total[q] = total[q] * (1 - share) + new[q] * share
        total["w"] = np.where(both, np.sqrt(total["w"] ** 2 + blend * w ** 2), np.maximum(total["w"], w))
        total["best"] = np.maximum(total["best"], w)

    add(ref)
    waiting = [k for k in range(len(F)) if k != ref]
    tried = {}
    while waiting:
        opts = sorted(((score[k, j], k, j) for k in waiting for j in maps if (k, j) not in tried), reverse=True)
        opts = [o for o in opts if o[0] >= MAYBE or o[1] in force]
        if not opts:
            break
        s, k, j = opts[0]
        progress(f"Lining up {names[k]}")
        tried[k, j] = True
        lo, hi = min(k, j), max(k, j)
        c = comp[lo, hi]
        if not c["pairs"] or len(c["pairs"]) < 3:
            continue
        step = _step(F[k], F[j], c["pairs"] if k == lo else [q[::-1] for q in c["pairs"]])
        fn = (lambda parent, step: lambda Y: step.back(parent(Y)))(chain[j], step)
        pl = Placed(dense(fn(canvas)))
        child = F[k]["merge"]
        # two rounds of fine adjustment against everything joined so far
        mean = 0.0
        for _ in range(2):
            mk = pl.warp(child["mask"].astype(np.uint8), nearest=True) > 0
            both = mk & (total["w"] > 0)
            if both.sum() < (4 * P) ** 2:
                break
            pl = _refine(pl, total["e"], child["e"], both)
        mk = pl.warp(child["mask"].astype(np.uint8), nearest=True) > 0
        both = mk & (total["w"] > 0)
        q = _in_box(both)
        _, mean = _agreement(total["e"][q], pl.warp(child["e"])[q], both[q])
        share = float(both.sum()) / max(mk.sum(), 1)
        ok = same_finger(s, mean, share)
        best = status[k]
        if best["agreement"] is None or mean > best["agreement"]:
            best.update(score=float(s), agreement=round(mean, 2), overlap=round(share, 2))
        if not ok and not (k in force):
            continue
        maps[k], masks[k] = pl, mk
        chain[k] = (lambda pm: lambda Y: _sample(pm, Y).astype(float))(pl.map)
        before = float((total["w"] > 0).sum())
        gain = float((mk & (total["w"] <= 0)).sum()) / before
        status[k].update(state="added" if ok else "forced", joined_to=j, score=float(s), agreement=round(mean, 2),
                         overlap=round(share, 2), new_area=round(gain, 3), matched=c["matched"], turned_deg=round(math.degrees(pl.forward([[0, 0]])[1]), 1),
                         reason="Lines up with the others." if ok else "Included because you asked, although it does not line up well.")
        add(k)
        waiting.remove(k)
    for k in waiting:
        q = status[k]
        q["can_force"] = any(len(comp[min(k, j), max(k, j)]["pairs"]) >= 3 for j in maps)
        q["reason"] = ("Too few points in common with the other images. It may show a different part of the finger, or another finger."
                       if q["score"] < MAYBE else "Some points match, but the ridges do not line up. It may be another finger.")
    progress("Reading the combined print")
    return _finish(results, names, F, maps, masks, status, total, ref)


def _finish(results, names, F, maps, masks, status, total, ref):
    union = total["w"] > 0
    union = cv2.morphologyEx(union.astype(np.uint8), cv2.MORPH_CLOSE, disk(P)) > 0
    y, x = np.nonzero(union)
    y0, y1, x0, x1 = max(y.min() - 14, 0), y.max() + 15, max(x.min() - 14, 0), x.max() + 15
    cut = np.s_[y0:y1, x0:x1]
    crop = lambda a: np.ascontiguousarray(a[cut])
    used = sorted(maps, key=lambda k: (k != ref, k))
    main = results[ref].report
    n, mask = crop(total["n"]), crop(union)
    n = np.where(crop(total["w"]) > 0, n, 0).astype(np.float32)
    g = np.where(crop(total["w"]) > 0, crop(total["g"]), 235).astype(np.uint8)
    sd = np.maximum(crop(total["sd"]), .05).astype(np.float32)
    sc = F[ref]["merge"]["scale"]
    # report positions in pixels of the merged picture, at the main image's own resolution
    size = (max(int(round(g.shape[1] / sc)), 1), max(int(round(g.shape[0] / sc)), 1))
    A = np.diag([g.shape[1] / size[0], g.shape[0] / size[1], 1.0])
    source = cv2.resize(g, size, interpolation=cv2.INTER_AREA if sc > 1 else cv2.INTER_CUBIC)
    known = not main["capture"]["ppi_source"].startswith("estimated")
    guessed = results[ref].guess
    p = Prepared(g, n, sd, mask, A, source, main["file"], ppi=main["capture"]["ppi"] if known or guessed else None, guess=guessed)
    res = measure(p)
    rep = res.report
    rep["capture"].update(ppi_source=main["capture"]["ppi_source"] + (", from the main image" if known else ""),
                          ridge_color=main["capture"]["ridge_color"], ridge_color_source=main["capture"]["ridge_color_source"], tilt_deg=None)

    # ---- how many images show each point?
    local = {k: Placed(crop(maps[k].map)) for k in used}
    pts, inner, clear = {}, {}, {}
    for k in used:
        m = F[k]["merge"]
        X, turn = local[k].forward([q[:2] for q in m["points"]]) if m["points"] else (np.zeros((0, 2)), 0.0)
        pts[k] = (X, np.array([q[2] for q in m["points"]]) + turn, np.array([q[3] for q in m["points"]]), [q[4] for q in m["points"]])
        d = cv2.distanceTransform(m["mask"].astype(np.uint8), cv2.DIST_L2, 5)
        inner[k] = local[k].warp((d > 2.2 * P).astype(np.uint8), nearest=True) > 0
        clear[k] = local[k].warp(m["clarity"])
    h, w = mask.shape

    def votes(x, y, a):
        seen, could = [], []
        i, j = int(np.clip(round(y), 0, h - 1)), int(np.clip(round(x), 0, w - 1))
        for k in used:
            X, an, cf, _ = pts[k]
            hit = False
            if len(X):
                d = np.hypot(X[:, 0] - x, X[:, 1] - y)
                near = (d < 1.35 * P) & (np.abs(angdiff(an, a)) < math.radians(40))
                hit = bool(near.any())
            if hit:
                seen.append(k)
                could.append(k)
            elif inner[k][i, j] and clear[k][i, j] > .45:
                could.append(k)
        return seen, could

    rows = rep["minutiae"]
    for m in rows:
        m["seen_in"], m["visible_in"] = votes(m["view"]["x"], m["view"]["y"], m["view"]["a"])
    # points that several images show but the merged picture blurred away
    V = np.array([[m["view"]["x"], m["view"]["y"]] for m in rows]).reshape(-1, 2)
    to = np.linalg.inv(A)
    extra = []
    for k in used:
        X, an, cf, ty = pts[k]
        for q in np.argsort(-cf):
            x, y = X[q]
            i, j = int(round(y)), int(round(x))
            if not (0 <= i < h and 0 <= j < w and mask[i, j]) or cf[q] < .6:
                continue
            if len(V) and np.hypot(*(V - X[q]).T).min() < 1.35 * P:
                continue
            seen, could = votes(x, y, an[q])
            if len(seen) >= 2 and len(seen) > .5 * len(could):
                o = to @ [x, y, 1]
                extra.append(dict(type=ty[q], x=round(float(o[0]), 1), y=round(float(o[1]), 1),
                                  angle_deg=int(round(math.degrees(-an[q]))) % 360, confidence=float(cf[q]), ridge_spacing_px=round(P / sc, 1),
                                  core_distance_ridges=None, core_ridge_count=None, nearest_point_ridges=round(float(np.hypot(*(V - X[q]).T).min() / P), 1) if len(V) else None,
                                  neighbors=[], part_of=None, on_crease=False, evidence=dict(ink=None, strength=None, clarity=round(float(clear[k][i, j]), 2), stability=None),
                                  view=dict(x=j, y=i, a=round(float(an[q] % (2 * np.pi)), 3)), seen_in=seen, visible_in=could))
                V = np.vstack([V, X[q]])
    ren = {}
    allrows = sorted(rows + extra, key=lambda m: (m["view"]["y"], m["view"]["x"]))
    for i, m in enumerate(allrows, 1):
        if "id" in m:
            ren[m["id"]] = i
        m["id"] = i
    for m in allrows:
        m["neighbors"] = [dict(id=ren[q["id"]], ridges=q["ridges"]) for q in m["neighbors"]]
        m["single_rating"] = m["confidence"]
        m["confidence"] = rate(m["confidence"], len(m["seen_in"]), len(m["visible_in"]))
    allrows = [m for m in allrows if m["confidence"] >= .35]
    keep = {m["id"] for m in allrows}
    for m in allrows:
        m["neighbors"] = [q for q in m["neighbors"] if q["id"] in keep]
    rep["minutiae"] = allrows
    s = rep["minutiae_summary"]
    s.update(total=len(allrows), high_confidence=sum(m["confidence"] >= .85 for m in allrows),
             seen_in_two_or_more=sum(len(m["seen_in"]) > 1 for m in allrows),
             density_per_cm2=round(len(allrows) / max(rep["capture"]["usable_area_mm2"], 1) * 100, 1),
             **{t: sum(m["type"] == t for m in allrows) for t in ("ending", "bifurcation", "crossover")})

    # ---- who covers what
    count = sum(crop(masks[k]).astype(int) for k in used)
    rep["merged"] = dict(
        used=len(used), given=len(results), main=ref,
        area_gain=round(float(union.sum()) / float(masks[ref].sum()) - 1, 3),
        covered_twice=round(float((count[mask] > 1).mean()), 2))
    rep["images"] = []
    for k, r in enumerate(results):
        q = dict(index=k, name=names[k], file=r.report["file"], pattern=r.report["pattern"]["name"], quality=r.report["quality"]["overall"],
                 minutiae=r.report["minutiae_summary"]["total"], warnings=r.report["warnings"], outline=None, **status[k])
        if k in maps:
            cs, _ = cv2.findContours(crop(masks[k]).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            c = max(cs, key=cv2.contourArea) if cs else np.zeros((0, 1, 2), int)
            q["outline"] = cv2.approxPolyDP(c, 2, True)[:, 0].tolist() if len(c) else []
        rep["images"].append(q)
    ramp = cv2.applyColorMap((np.clip(count / max(count.max(), 2), 0, 1) * 235).astype(np.uint8), cv2.COLORMAP_VIRIDIS)
    ridges = res.images["enhanced"].astype(np.float32)[..., None] / 255
    ramp = (ramp * (.45 + .55 * ridges)).astype(np.uint8)
    ramp[~mask] = 255
    res.images["coverage"] = ramp
    res.images["source"], rep["source_scale"] = results[ref].images["source"], main["source_scale"]
    if rep["capture"]["scale_guess"]:                    # the joined outline, but the main image's camera
        cues = rep["capture"]["scale_cues"]
        cues.update({k: main["capture"]["scale_cues"][k] for k in ("camera", "focal_35mm", "diagonal_px", "stretch")})
        rep["capture"]["scale_guess"] = scaleguess.guess(cues)
    return res


# Fitted by merging some images of a finger and checking each point against a merge of
# the others. For fingers left out of the fit, points rated 0.92+ were found again 94% of
# the time and points rated 0.5 to 0.7 were found again 61% of the time.
VOTES = (.9, .5, .5, .85)


def rate(conf, seen, could):
    """Combine the merged picture's own rating with how many images show the point."""
    a, b, c, d = VOTES
    x = math.log(min(max(conf, .02), .98) / (1 - min(max(conf, .02), .98)))
    z = a + b * x + c * (seen - 1) - d * (could - seen)
    return round(float(np.clip(1 / (1 + math.exp(-z)), .02, .99)), 2)

