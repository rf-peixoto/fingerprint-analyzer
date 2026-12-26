"""Guess how many pixels make an inch when nothing in the picture tells.

Three things in the picture help, each with a published table of what is normal:
  1. the distance between ridges: 22 studied groups of men and women, and a formula for children
  2. the size of the print, if it is a flat press and all of it shows: NIST's measurements by sex, age and finger
  3. how much ridges tighten in one direction, which gives away a tilted camera
Hints from the person choose which parts of the tables apply. The answer is a range, never a
measurement, so it does not count as a real scale for the sex and age estimates.
"""
from __future__ import annotations

import math

import numpy as np

import traits

SOURCES = [
    ("Ridge density in 22 groups, Sharma et al. 2021", "https://pmc.ncbi.nlm.nih.gov/articles/PMC8689342"),
    ("Sizes of flat prints by age, sex and finger, NIST", "https://www.nist.gov/document/fingersizeagepdf"),
    ("Ridge spacing by age and sex, Burchill et al. 2023", "https://pmc.ncbi.nlm.nih.gov/articles/PMC10428107/"),
]
FINGERS = ("index", "middle", "ring", "little")
# Mean width and height in mm of flat prints, index to little finger, averaged over both hands.
# NIST gives one group for ages 10 to 30, one for 31 to 60 and one for 61 and up; thumbs were not measured.
SIZES = {
    ("male", "adult"): ((14.53, 15.07, 14.53, 13.51), (23.77, 24.24, 24.84, 21.21)),
    ("female", "adult"): ((13.16, 13.46, 13.15, 11.92), (21.66, 22.38, 22.30, 19.15)),
    ("male", "middle"): ((15.12, 15.54, 15.00, 13.82), (23.85, 24.22, 24.60, 21.17)),
    ("female", "middle"): ((13.77, 13.98, 13.51, 12.15), (21.68, 22.27, 22.02, 18.93)),
    ("male", "older"): ((15.88, 16.03, 15.51, 13.92), (24.11, 24.40, 24.04, 20.89)),
    ("female", "older"): ((14.68, 14.76, 14.20, 12.58), (21.81, 22.30, 21.59, 18.56)),
}
SPREAD = .15             # NIST's own spread is about .10; wider because their pictures were trimmed to the fingertip
# Ridge spacing in mm that this program measures on real 500 ppi scans: 10 fingers of students, 8 scans each (FVC2002 DB1 B).
# It counts for a quarter of the adult table, because the studies counted ridges by hand in one corner of the print.
OWN = dict(mean=.513, sd=.045, weight=.25)
AGES = {"child": (4, 9), "teen": (10, 15), "adult": (16, 30), "middle": (31, 60), "older": (61, 90)}
KINDS = ("flat", "rolled", "photo")
SEXES = ("female", "male")
# ridges on flat scans are not equally spaced in all directions: mean and spread measured on 80 public scans
FLAT_STRETCH, FLAT_SPREAD = (-.111, .014), .08
MM = np.exp(np.linspace(math.log(.14), math.log(1.0), 1200))     # ridge spacings considered


def _normal(x, m, s):
    return np.exp(-((x - m) / s) ** 2 / 2) / (s * 2.5066)


def _ridge_table(sex, age):
    """How common each spacing in MM is in a group, per unit of log spacing."""
    if age in ("child", "teen"):                         # Kamp et al. 1999, no difference between the sexes
        lo, hi = AGES[age]
        p = sum(_normal(MM, (12 * a + 118) / 614, .045) for a in range(lo, hi + 1)) / (hi - lo + 1)
        return p * MM
    # adults: every studied group counts the same. One study found wider ridges in older people.
    wider = {"older": 1.08, "middle": 1.03}.get(age, 1.0)
    k = 0 if sex == "male" else 2
    density = 5 * math.sqrt(2) / (MM / wider)
    studies = sum(_normal(density, s[1 + k], s[2 + k]) for s in traits.STUDIES) / len(traits.STUDIES) * density
    return (1 - OWN["weight"]) * studies + OWN["weight"] * _normal(MM / wider, OWN["mean"], OWN["sd"]) * MM / wider


def tilt(stretch):
    """Camera tilt in degrees and the share by which it narrows the ridges, from their spacing by direction."""
    d = math.hypot(stretch[0] - FLAT_STRETCH[0], stretch[1] - FLAT_STRETCH[1])
    d *= max(0.0, 1 - 2 * FLAT_SPREAD ** 2 / max(d * d, 1e-9))            # small differences are natural
    k = math.sqrt((1 - min(d, .8)) / (1 + min(d, .8)))
    return math.degrees(math.acos(k)), math.sqrt(k)


def _summary(p, spacing_px):
    """Middle and 80% range in ppi of a spread over MM."""
    c = np.cumsum(p) / p.sum()
    a, m, b = (float(np.interp(q, c, MM)) for q in (.1, .5, .9))
    f = lambda mm: spacing_px / mm * 25.4
    return dict(ppi=round(f(m)), low=round(f(b)), high=round(f(a)))


def guess(cues, hints=None):
    """cues: from the analysis. hints: sex, age, finger and kind, each optional."""
    hints = hints or {}
    pick = lambda k, ok: hints.get(k) if hints.get(k) in ok else None
    sex, age, kind = pick("sex", SEXES), pick("age", AGES), pick("kind", KINDS)
    finger = pick("finger", FINGERS + ("thumb",))
    camera = bool(cues.get("camera"))
    photo = kind == "photo" or (kind is None and camera)
    s, used, lean = float(cues["spacing_px"]), [], None
    angle = None
    if photo and cues.get("stretch"):
        angle, narrow = tilt(cues["stretch"])
        s /= narrow
    ages = [age] if age else ["adult", "middle", "older"]                 # adults unless told otherwise
    groups = [(x, a) for x in ([sex] if sex else SEXES) for a in ages]
    ridge = {g: _ridge_table(*g) for g in groups}
    alone = sum(ridge.values())
    used.append(dict(name="Ridge spacing", **_summary(alone, s)))

    # Size counts only if the person says it is a flat press and all of it shows. Tried on 80 real scans,
    # looser rules made the guess worse: many presses reach past the fingertip or are cut off.
    whole = not (cues["cut"]["sides"] or cues["cut"]["ends"])
    sized = kind == "flat" and whole and finger != "thumb" and age not in ("child", "teen")
    total, size_only = np.zeros_like(MM), np.zeros_like(MM)
    for g in groups:
        fit = np.zeros_like(MM)
        if sized:
            fingers = [FINGERS.index(finger)] if finger in FINGERS else range(4)
            for i in fingers:
                x, y = (np.log(cues[k] * MM / s / SIZES[g][n][i]) for n, k in enumerate(("width_px", "height_px")))
                fit += (_normal(x, 0, SPREAD) * _normal(y, 0, SPREAD)) ** .5 / len(fingers)     # the two are related, so together they count as one
            size_only += fit
        total += ridge[g] * (.7 * fit + .3 * .5 if sized else 1)
    if sized:
        used.append(dict(name="Size of the print", **_summary(size_only, s)))
    elif kind == "flat":
        used.append(dict(name="Size of the print", text="not used, because part of the print is cut off" if not whole else "not used, because there are no figures for this finger or age"))
    if photo:                                                             # curved skin and unknown focus: be less sure
        k = np.exp(-(np.arange(-80, 81) * math.log(MM[1] / MM[0]) / .09) ** 2 / 2)
        total = np.convolve(total, k / k.sum(), "same")
    out = _summary(total, s)
    out["within"] = round((out["high"] / out["low"]) ** .5 - 1, 2)
    if angle is not None:
        used.append(dict(name="Camera tilt", text=f"about {round(angle / 5) * 5}°, corrected" if angle >= 20 else "none that stands out"))

    # an untouched scan has one of a few usual settings
    if not photo:
        mm = {p: s / p * 25.4 for p in traits.SCANNERS}
        like = {p: k * float(np.interp(mm[p], MM, total / total.max(), 0, 0)) for p, k in traits.SCANNERS.items()}
        best = max(like, key=like.get)
        if like[best] > 0 and like[best] / sum(like.values()) >= .5 and out["low"] * .9 < best < out["high"] * 1.1:
            out["scanner"] = dict(ppi=best, chance=round(like[best] / sum(like.values()), 2))
    # with the lens known, the scale gives the distance
    if cues.get("focal_35mm"):
        away = lambda ppi: 25.4 / ppi * cues["diagonal_px"] * cues["focal_35mm"] / 43.27 / 10
        out["distance_cm"] = [round(away(out["high"])), round(away(out["low"]))]
    return dict(out, used=used, sources=SOURCES)
