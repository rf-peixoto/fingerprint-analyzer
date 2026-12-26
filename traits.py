"""Rough, study-only estimates that research has tried to read from fingerprints.

Nothing here is reliable for one person. Each function returns the published numbers it
rests on, and says so when there is not enough to go on. All of them need a real scale:
if the scale itself was guessed from average ridge spacing, the answer would be circular.
"""
from __future__ import annotations

import math

import numpy as np

# Ridges per 25 mm2 on the radial side of the fingertip: men's mean and SD, women's mean and SD.
# From the tables in Sharma et al. 2021, "Sex estimation from fingerprint ridge density".
STUDIES = [
    ("Alabama, USA (1)", 10.90, 1.15, 12.61, 1.43), ("Alabama, USA (2)", 11.14, 1.31, 13.32, 1.24),
    ("Madrid 2008", 16.23, 1.39, 17.91, 1.47), ("Udupi, India", 11.05, 1.11, 14.20, .63),
    ("Udupi, Chinese group", 11.73, 1.07, 14.15, 1.04), ("Udupi, Malaysian group", 11.44, .99, 13.63, .91),
    ("Salta, Argentina", 16.62, 2.71, 17.82, 2.87), ("Mysore, India", 12.57, 1.49, 14.14, 1.68),
    ("Kangra, India", 15.84, 1.23, 17.94, 1.23), ("Ramal, Argentina", 17.04, 1.68, 19.08, 1.84),
    ("Puna-Quebrada, Argentina", 16.67, 1.78, 18.47, 1.56), ("Madrid 2014", 16.85, 1.76, 19.11, 1.79),
    ("Minya, Egypt", 20.50, 1.97, 21.36, 2.65), ("Buenos Aires, Argentina", 15.56, 1.49, 17.82, 1.36),
    ("Chubut, Argentina", 16.08, 1.47, 18.36, 1.83), ("Khon Kaen, Thailand", 15.97, 1.16, 17.23, 1.17),
    ("Khartoum, Sudan", 12.80, .92, 14.50, 1.18), ("Quezon City, Philippines", 14.57, 1.43, 15.89, 1.69),
    ("Belgaum, India", 13.56, 1.38, 16.92, 1.48), ("Madrid, ages 18 to 30", 16.19, 1.22, 18.24, 1.66),
    ("Madrid, ages 55 to 60", 14.22, 1.07, 15.81, 1.21), ("Patiala, India", 12.32, 1.72, 13.94, 1.55),
]
_T = np.array([s[1:] for s in STUDIES])

SOURCES = {
    "sex": [("Sharma et al. 2021, review of ridge density studies", "https://pmc.ncbi.nlm.nih.gov/articles/PMC8689342")],
    "age": [("Burchill et al. 2023, ridge density by age and sex", "https://pmc.ncbi.nlm.nih.gov/articles/PMC10428107/"),
            ("Rijksmuseum sculpture study 2023, ridge breadth groups", "https://pmc.ncbi.nlm.nih.gov/articles/PMC10511186/")],
    "health": [("Review of hand and finger patterns in medical conditions", "https://pmc.ncbi.nlm.nih.gov/articles/PMC8906331"),
               ("Review of high blood pressure and fingerprints", "https://pmc.ncbi.nlm.nih.gov/articles/PMC4534102"),
               ("CMAJ history of fingerprints in medicine", "https://www.cmaj.ca/custom-print/121908")],
}


def _pdf(x, m, s):
    return np.exp(-((x - m) / s) ** 2 / 2) / s


def _chance_female(rd):
    """Chance of a woman's print if every studied group is equally likely, and sexes are too."""
    f, m = _pdf(rd, _T[:, 2], _T[:, 3]).sum(), _pdf(rd, _T[:, 0], _T[:, 1]).sum()
    return float((f + 1e-9) / (f + m + 2e-9))


def best_accuracy():
    """How often the sex estimate would be right for people drawn from these same studies."""
    x = np.linspace(4, 34, 3001)
    f = sum(_pdf(x, t[2], t[3]) for t in _T)
    m = sum(_pdf(x, t[0], t[1]) for t in _T)
    return float(np.maximum(f, m).sum() / (f + m).sum())


def sex_hint(density):
    """density: ridges per 25 mm2 in the upper part of the print, from a real scale."""
    out = dict(sources=SOURCES["sex"], method="Women's ridges are finer on average, so more of them fit in the same area.")
    if density is None:
        return dict(out, status="needs_scale", text="This needs the real scale of the image.")
    if not 8 <= density <= 26:
        return dict(out, status="out_of_range", density=round(density, 1),
                    text="The ridge density is outside the range seen in adults, so no estimate is made. Check the scale.")
    p = _chance_female(density)
    # how much the answer depends on which group the person comes from
    each = _pdf(density, _T[:, 2], _T[:, 3]) / (_pdf(density, _T[:, 2], _T[:, 3]) + _pdf(density, _T[:, 0], _T[:, 1]) + 1e-12)
    votes = int((each > .5).sum())
    lean = "female" if p > .5 else "male"
    strength = "No clear lean" if max(p, 1 - p) < .6 else f"Leans {lean}, weakly" if max(p, 1 - p) < .75 else f"Leans {lean}"
    return dict(out, status="ok", density=round(density, 1), female=round(p, 2), male=round(1 - p, 2),
                studies=len(STUDIES), studies_female=votes, best_accuracy=round(best_accuracy(), 2),
                text=f"{strength}. Judged separately, {votes} of {len(STUDIES)} studied groups would say female and {len(STUDIES) - votes} male.",
                caution=f"With perfect measurements this method would still be right only about {best_accuracy():.0%} of the time, "
                        "and guessing gives 50%. Teenagers and people with small hands also have fine ridges.")


def age_hint(spacing_mm):
    """spacing_mm: distance from ridge to ridge, from a real scale."""
    out = dict(sources=SOURCES["age"], method="Ridges widen as a child's hand grows, then stay the same in adults.")
    if spacing_mm is None:
        return dict(out, status="needs_scale", text="This needs the real scale of the image.")
    if not .15 <= spacing_mm <= .8:
        return dict(out, status="out_of_range", spacing_mm=round(spacing_mm, 2), text="The ridge spacing is not believable for a finger. Check the scale.")
    child = None
    if spacing_mm < .4:
        # Kamp et al. 1999: age in months = 614 x ridge breadth in mm - 112, give or take 4.5 years
        y = max((614 * spacing_mm - 112) / 12, 0)
        child = dict(years=round(y, 1), low=round(max(y - 4.5, 0), 1), high=round(y + 4.5, 1))
    if spacing_mm < .37:
        text = "Fine ridges, as in children. Adults in some of the studied groups have ridges this fine too."
    elif spacing_mm < .4:
        text = "Borderline: an older child, or an adult with fine ridges."
    elif spacing_mm <= .52:
        text = "A teenager or an adult. It cannot be narrowed further."
    else:
        text = "Probably an adult. One study found ridges this wide only in men, but other groups differ."
    return dict(out, status="ok", spacing_mm=round(spacing_mm, 2), if_child=child, text=text,
                caution="Adult age cannot be read from ridge spacing at all.")


_COMMON = "This says nothing about the health of the person who left this print. Only a clinician and proper tests can answer that."


def health_notes(pattern):
    """What research reports about groups with this pattern. Never a statement about the person."""
    notes = {
        "Loop": ["Studies report mostly ulnar loops in people with Down syndrome. Ulnar loops are also the most common pattern in everyone else.",
                 "Even in Down syndrome, prints can look entirely ordinary, so doctors use a chromosome test instead."],
        "Whorl": ["Several studies found somewhat more whorls in people with high blood pressure. A review called the link unsettled because of weaknesses in those studies.",
                  "Whorls are common in healthy people, so one whorl carries no useful information."],
        "Arch": ["Studies report more arches in some rare chromosome conditions, such as Klinefelter syndrome, judged over all ten fingers.",
                 "One arch on one finger is ordinary."],
    }
    key = "Arch" if "arch" in pattern.lower() else pattern.split(",")[0]
    return dict(status="ok" if key in notes else "none", notes=notes.get(key, ["The pattern is not clear enough to look up."]),
                caution=_COMMON, sources=SOURCES["health"])


# --------------------------------------------------------------------------- scale
# usual scanner settings and how common they are, a rough assumption
SCANNERS = {500: .74, 1000: .12, 600: .06, 300: .05, 1200: .03}


def camera_ppi(meta, spacing_px):
    """Pixels per inch at the finger, if the camera saved its distance and lens. Rare on phones."""
    c = meta.get("camera_geometry")
    if not c:
        return None
    diagonal_mm = 43.27 * c["distance_mm"] / c["focal_35mm"]
    ppi = math.hypot(meta["width_px"], meta["height_px"]) / diagonal_mm * 25.4
    return ppi if .3 < spacing_px / ppi * 25.4 < .7 else None
