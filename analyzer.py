"""Fingerprint image analysis engine (no web code in here).

Pipeline
    load -> estimate ridge spacing -> rescale so ridges are 9 px apart
    -> fix polarity -> even out lighting/contrast -> find usable area
    -> straighten -> ridge direction and spacing maps -> Gabor enhancement
    -> skeleton -> clean-up -> minutiae, cores, deltas, pattern, quality

Rescaling to a fixed ridge spacing is what lets one set of thresholds work for
a small scan, a 1000 ppi scan and a phone photo alike.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from scipy import fft
from PIL import ExifTags, Image, ImageCms, ImageOps
from skimage.morphology import skeletonize

import scaleguess
import traits

P = 9.0                      # working ridge spacing, px (typical of a 500 ppi scan)
MAX_WORK = 1300              # longest side of the working image, px
Image.MAX_IMAGE_PIXELS = 60_000_000


class AnalysisError(ValueError):
    """A problem worth explaining to the person who uploaded the image."""


# --------------------------------------------------------------------------- helpers
def blur(a, s):
    return cv2.GaussianBlur(np.asarray(a, np.float32), (0, 0), float(s))


def disk(r):
    r = max(1, int(round(r)))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def angdiff(a, b, period=2 * np.pi):
    """Smallest signed difference a-b on a circle of the given period."""
    return (a - b + period / 2) % period - period / 2


def level(v, bad, good):
    """Map v linearly so that bad -> 0 and good -> 1 (works in either direction)."""
    return float(np.clip((v - bad) / (good - bad), 0, 1))


# --------------------------------------------------------------------------- loading
def load_image(data: bytes, filename: str = ""):
    try:
        im = im0 = Image.open(io.BytesIO(data))
        fmt, mode, size, info = im.format, im.mode, im.size, dict(im.info)
        exif = im.getexif()
        im.load()
        im = ImageOps.exif_transpose(im)
    except Image.DecompressionBombError:
        raise AnalysisError("This image has too many pixels. Please resize it below 60 megapixels.")
    except Exception:
        raise AnalysisError("This file could not be read as an image.")

    if "A" in im.getbands() or "transparency" in im.info:
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
    if im.mode.startswith("I") or im.mode == "F":          # 16-bit scans
        a = np.asarray(im, np.float32)
        lo, hi = np.percentile(a, [0.1, 99.9])
        gray = np.clip((a - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    else:
        gray = np.asarray(im.convert("L"))
    if min(gray.shape) < 64:
        raise AnalysisError("This image is too small. At least 64 pixels per side is needed.")

    return gray, read_metadata(data, filename, im0, exif, info, fmt, mode, size, gray)


EXIF_KEEP = ("Make", "Model", "LensModel", "Software", "DateTime", "DateTimeOriginal", "ExposureTime", "FNumber",
             "ISOSpeedRatings", "FocalLength", "Flash", "Orientation", "Artist", "Copyright", "ImageDescription")


def read_metadata(data, filename, im, exif, info, fmt, mode, size, gray):
    """Everything the file says about itself, plus simple brightness statistics."""
    def number(v):
        try:
            v = float(v)
            return v if math.isfinite(v) else None
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    dpi = info.get("dpi")
    dpi = number(dpi[0]) if isinstance(dpi, tuple) and dpi else None
    dpi = round(dpi) if dpi and dpi > 1 else None
    tags = {}
    try:
        pairs = list(exif.items()) + list(exif.get_ifd(0x8769).items())
        gps = exif.get_ifd(0x8825)
    except Exception:
        pairs, gps = [], {}
    for k, v in pairs:
        name = ExifTags.TAGS.get(k, "")
        if name not in EXIF_KEEP:
            continue
        if name == "ExposureTime" and number(v):
            v = f"1/{round(1 / float(v))} s" if float(v) < .5 else f"{float(v):g} s"
        elif name in ("FNumber", "FocalLength") and number(v):
            v = f"f/{float(v):g}" if name == "FNumber" else f"{float(v):g} mm"
        elif name == "Flash" and isinstance(v, int):
            v = "fired" if v & 1 else "did not fire"
        tags[name] = str(v).strip("\x00 ")[:160]
    geometry = None                                      # lets the real size be worked out, when saved
    lens = {ExifTags.TAGS.get(k, ""): v for k, v in pairs}
    d, f = number(lens.get("SubjectDistance")), number(lens.get("FocalLengthIn35mmFilm"))
    if d and f and .02 < d < 5:
        geometry = dict(distance_mm=round(d * 1000), focal_35mm=round(f))
    location = None
    try:
        deg = lambda q: float(q[0]) + float(q[1]) / 60 + float(q[2]) / 3600
        lat = deg(gps[2]) * (-1 if gps.get(1) == "S" else 1)
        lon = deg(gps[4]) * (-1 if gps.get(3) == "W" else 1)
        if math.isfinite(lat) and math.isfinite(lon):
            location = [round(lat, 6), round(lon, 6)]
    except Exception:
        pass
    icc = None
    if info.get("icc_profile"):
        try:
            icc = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(info["icc_profile"]))).strip()[:80]
        except Exception:
            icc = "present, unreadable"
    jpeg = None
    q = getattr(im, "quantization", None)
    if fmt == "JPEG" and q:
        # compare with the standard table at quality 50 to estimate the save quality
        k = sum(q[min(q)]) / 3685 * 100
        jpeg = int(np.clip(round((200 - k) / 2 if k <= 100 else 5000 / k), 1, 100))
    depth = {"1": 1, "I;16": 16, "I;16B": 16, "I;16L": 16, "I": 32, "F": 32}.get(mode, 8)
    hist = np.bincount(gray.ravel(), minlength=256) / gray.size
    nz = hist[hist > 0]
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA).astype(int)
    bits = (small[:, 1:] > small[:, :-1]).ravel()
    return {
        "filename": filename, "format": fmt, "color_mode": mode, "bit_depth": depth,
        "width_px": size[0], "height_px": size[1], "megapixels": round(size[0] * size[1] / 1e6, 2),
        "file_size_bytes": len(data), "bits_per_pixel": round(len(data) * 8 / (size[0] * size[1]), 2),
        "dpi_tag": dpi, "compression": str(info["compression"])[:40] if info.get("compression") else None,
        "jpeg_quality_estimate": jpeg, "progressive": bool(info.get("progressive")) if fmt == "JPEG" else None,
        "color_profile": icc, "pages": getattr(im, "n_frames", 1),
        "transparency": "A" in mode or "transparency" in info,
        "exif": tags, "gps": location, "camera_geometry": geometry, "focal_35mm": round(number(lens.get("FocalLengthIn35mmFilm")) or 0) or None,
        "pixels": {
            "mean_brightness": round(float(gray.mean()), 1), "brightness_spread": round(float(gray.std()), 1),
            "darkest": int(gray.min()), "brightest": int(gray.max()), "gray_levels_used": int((hist > 0).sum()),
            "entropy_bits": round(float(-(nz * np.log2(nz)).sum()), 2),
            "pure_black_share": round(float(hist[0]), 4), "pure_white_share": round(float(hist[255]), 4),
            "histogram": [int(v) for v in np.bincount(gray.ravel() // 8, minlength=32)],
        },
        "hashes": {
            "sha512": hashlib.sha512(data).hexdigest(),
            "blake2b": hashlib.blake2b(data).hexdigest(),
            "perceptual_dhash": f"{int(''.join('1' if b else '0' for b in bits), 2):016x}",
        },
    }


# --------------------------------------------------------------------------- ridge spacing
def ridge_spacing(gray, lo=3.2, hi=40.0):
    """Ridge spacing in px and a 0-1 confidence, from local Fourier spectra.

    Ridges make a strong pair of peaks in a local spectrum. Several window
    sizes are tried because the right one depends on the unknown spacing.
    """
    g = gray.astype(np.float32)
    best = (None, 0.0)
    for w in (32, 64, 128, 256):
        if w > min(g.shape):
            break
        hp = g - blur(g, w / 5)
        n = w * 2
        yy, xx = np.indices((n, n)) - n // 2
        r = np.hypot(yy, xx)
        band = (r >= n / min(hi, w / 3.5)) & (r <= n / lo)
        if not band.any():
            continue
        han = np.outer(np.hanning(w), np.hanning(w))
        k = {32: 14, 64: 14, 128: 10, 256: 6}[w]
        ys = np.unique(np.linspace(0, g.shape[0] - w, k).astype(int))
        xs = np.unique(np.linspace(0, g.shape[1] - w, k).astype(int))
        tiles = [hp[y:y + w, x:x + w] for y in ys for x in xs]
        sds = [float(t.std()) for t in tiles]
        # flat tiles hold no ridges, so they are skipped before the costly transform
        floor = max(2, 0.35 * np.percentile(sds, 90))
        res = []
        busy = [i for i, sd in enumerate(sds) if sd > floor]
        han = han.astype(np.float32)
        for a in range(0, len(busy), 16):
            batch = np.stack([(tiles[i] - tiles[i].mean()) * han for i in busy[a:a + 16]])
            Fs = np.abs(fft.fftshift(fft.fft2(batch, (n, n), workers=2), axes=(1, 2))) ** 2 * band
            for i, F in zip(busy[a:a + 16], Fs):
                py, px = divmod(int(F.argmax()), n)
                near = lambda a, b: F[max(a - 4, 0):a + 5, max(b - 4, 0):b + 5].sum()
                share = (near(py, px) + near(n - py, n - px)) / (F.sum() + 1e-9)
                res.append((n / max(r[py, px], 1), share, sds[i]))
        if not res:
            continue
        a = np.array(res)
        a = a[a[:, 1] >= np.percentile(a[:, 1], 50)]
        med = float(np.median(a[:, 0]))
        if med > w / 3.8:            # stuck at the longest spacing this window can see
            continue
        agree = float(np.mean(np.abs(a[:, 0] / med - 1) < 0.25))
        score = float(a[:, 1].mean()) * agree
        # a small window cannot see wide ridges and settles on something finer, so a clear
        # answer from a larger window wins when it is much wider
        wider = best[0] is not None and med > 1.5 * best[0] and score > max(.5, .6 * best[1])
        if score > best[1] * 1.05 or wider:
            best = (med, score)
    return best


# --------------------------------------------------------------------------- normalise, segment
def flat_padding(g):
    """Areas of one exact colour touching the image border, such as the canvas
    around a rotated scan. Their edges look like ridges, so they are kept away from."""
    flat = (cv2.dilate(g, np.ones((3, 3), np.uint8)) - cv2.erode(g, np.ones((3, 3), np.uint8)) <= 2)
    flat = cv2.morphologyEx(flat.astype(np.uint8), cv2.MORPH_OPEN, disk(P * .7))
    k, lab = cv2.connectedComponents(flat)
    rim = np.unique(np.concatenate([lab[2], lab[-3], lab[:, 2], lab[:, -3]]))
    keep = np.zeros(k, bool)
    for i in rim[rim > 0]:
        keep[i] = g[lab == i].std() < 1.5     # one colour throughout, unlike a real sensor background
    return keep[lab]


def is_inverted(g, mask, padding):
    """True if ridges look lighter than valleys, judged from the empty background."""
    outside = cv2.erode((~mask).astype(np.uint8), disk(P)) > 0
    if (outside & ~padding).mean() > 0.04:             # real sensor background beats added canvas
        outside &= ~padding
    if outside.mean() < 0.04 or mask.sum() < 100:
        return False
    v = g[mask]
    lo, hi = np.percentile(v, [10, 90])
    return bool(np.median(g[outside]) < lo + 0.2 * (hi - lo))


def normalise(g):
    """Flatten lighting and give every region the same contrast. Ridges positive."""
    g = cv2.medianBlur(g, 3) if impulse_noise(g) > 0.01 else g
    f = blur(g, 0.8)
    x = f - blur(f, P * 1.3)
    sd = np.sqrt(blur(x * x, P * 1.6))
    ref = np.percentile(sd, 92)
    return -x / (sd + 0.08 * ref + 1e-3), sd


def impulse_noise(g):
    m = cv2.medianBlur(g, 3)
    return float(np.mean((np.abs(g.astype(int) - m) > 60) & ((g < 8) | (g > 247))
                         & (np.abs(cv2.medianBlur(m, 3).astype(int) - m) < 40)))


def tensor(n, sigma):
    """Ridge direction (radians, image axes, mod pi) and coherence 0-1."""
    s = blur(n, 1.0)
    gx, gy = cv2.Sobel(s, cv2.CV_32F, 1, 0), cv2.Sobel(s, cv2.CV_32F, 0, 1)
    a, b, c = blur(gx * gx, sigma), blur(gy * gy, sigma), blur(gx * gy, sigma)
    C, S = a - b, 2 * c
    e = a + b + 1e-6
    return C / e, S / e                    # doubled-angle vector of the *gradient*


def filter_bank(n, sigma):
    """Same outputs as tensor(), from long filters at 12 angles. They bridge the
    dots that dry skin leaves in place of ridges, which defeat a plain gradient."""
    k = 21
    n = np.tanh(n)                                # stops single dark dots from dominating
    yy, xx = np.mgrid[-k:k + 1, -k:k + 1].astype(np.float32)
    C = S = T = 0
    for t in np.arange(12) * np.pi / 12:
        u, v = -xx * math.sin(t) + yy * math.cos(t), xx * math.cos(t) + yy * math.sin(t)
        env = np.exp(-u * u / (2 * (.45 * P) ** 2) - v * v / (2 * (1.0 * P) ** 2))
        g = env * np.cos(2 * np.pi * u / P)
        g -= env * g.sum() / env.sum()
        E = blur(cv2.filter2D(n, cv2.CV_32F, g / np.abs(g).sum(), borderType=cv2.BORDER_REFLECT) ** 2, sigma)
        C, S, T = C - E * math.cos(2 * t), S - E * math.sin(2 * t), T + E
    T = T + 1e-3
    return C / T, S / T


def direction_map(n):
    """Fine directions where they are clear, smoother ones where they are not."""
    C1, S1 = tensor(n, P * 0.8)
    coh = np.hypot(C1, S1)
    C2, S2 = filter_bank(n, P * 1.0)
    a2 = np.hypot(C2, S2) + 1e-6
    C2, S2 = C2 / np.maximum(a2, .5), S2 / np.maximum(a2, .5)
    coh = np.maximum(coh, np.clip((a2 - .3) / .5, 0, 1))
    w = np.clip((coh - 0.4) / 0.4, 0, 1)
    C, S = w * C1 + (1 - w) * C2, w * S1 + (1 - w) * S2
    C, S = blur(C, P * 0.5), blur(S, P * 0.5)
    th = (0.5 * np.arctan2(S, C) + np.pi / 2) % np.pi
    return th, coh, C, S


def segment(n, sd, padding):
    """Mask of the area that really contains ridges."""
    C, S = filter_bank(n, P * 1.0)
    coh = np.hypot(C, S)
    # share of the texture that sits at ridge scale: low for noise, high for ridges
    band = blur(n, P * 0.16) - blur(n, P * 0.55)
    ref = np.percentile(sd, 95)
    m = (sd > 0.17 * ref) & (blur(coh, P * .8) > 0.29)          # sure areas are kept below
    m &= blur(band * band, P) > 0.05
    away = cv2.dilate(padding.astype(np.uint8), disk(P * 1.3)) > 0
    m &= ~away
    m = m.astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, disk(P * 1.4))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, disk(P * 1.8))
    k, lab, st, _ = cv2.connectedComponentsWithStats(m)
    sure = np.bincount(lab[(coh > 0.45) & (m > 0)], minlength=k)
    st[sure < (4 * P) ** 2, cv2.CC_STAT_AREA] = 0
    if k < 2 or not st[1:, cv2.CC_STAT_AREA].any():
        return np.zeros(n.shape, bool)
    m = (lab == 1 + st[1:, cv2.CC_STAT_AREA].argmax()).astype(np.uint8)
    pad = cv2.copyMakeBorder(m, 30, 30, 30, 30, cv2.BORDER_CONSTANT)
    pad = cv2.morphologyEx(pad, cv2.MORPH_CLOSE, disk(25))
    cs, _ = cv2.findContours(pad, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(pad, cs, -1, 1, -1)            # fill holes such as a noisy core
    return (cv2.morphologyEx(pad, cv2.MORPH_OPEN, disk(P * 1.5))[30:-30, 30:-30] > 0) & ~away


def tilt_of(mask):
    """Finger tilt in degrees (clockwise positive) and elongation, from the outline."""
    y, x = np.nonzero(mask)
    ev, vec = np.linalg.eigh(np.cov(np.vstack([x, y])))
    vx, vy = vec[:, 1]
    if vy > 0:
        vx, vy = -vx, -vy
    return math.degrees(math.atan2(vx, -vy)), math.sqrt(ev[1] / max(ev[0], 1e-6))


# --------------------------------------------------------------------------- enhancement
def spacing_map(n, mask):
    """Local ridge spacing across the print, in working px."""
    w, step = 64, 20
    h, W = n.shape
    ys, xs = np.arange(0, max(h, w), step), np.arange(0, max(W, w), step)
    pad = cv2.copyMakeBorder(n * mask, w // 2, w, w // 2, w, cv2.BORDER_CONSTANT)
    han, N = np.outer(np.hanning(w), np.hanning(w)), 192
    yy, xx = np.indices((N, N)) - N // 2
    r = np.hypot(yy, xx)
    band = (r > N / 15) & (r < N / 5.5)
    val, wt = np.zeros((len(ys), len(xs)), np.float32), np.zeros((len(ys), len(xs)), np.float32)
    han = han.astype(np.float32)
    spots = [(i, j) for i, y in enumerate(ys) for j, x in enumerate(xs) if y < h and x < W and mask[y, x]]
    for a in range(0, len(spots), 32):
        part = spots[a:a + 32]
        batch = np.stack([pad[ys[i]:ys[i] + w, xs[j]:xs[j] + w] * han for i, j in part]).astype(np.float32)
        Fs = np.abs(fft.fftshift(fft.fft2(batch, (N, N), workers=2), axes=(1, 2))) ** 2 * band
        for (i, j), F in zip(part, Fs):
            py, px = divmod(int(F.argmax()), N)
            box = np.s_[max(py - 3, 0):py + 4, max(px - 3, 0):px + 4]
            q = F[box]
            val[i, j] = N / ((r[box] * q).sum() / (q.sum() + 1e-9) + 1e-9)
            wt[i, j] = 2 * q.sum() / (F.sum() + 1e-9)
    ok = wt > 0.25
    if ok.sum() < 3:
        return np.full(n.shape, P, np.float32)
    med = float(np.median(val[ok]))
    wt = np.where(ok & (np.abs(val / med - 1) < 0.35), wt, 0)
    sm = (blur(val * wt, 1.2) + 1e-3 * med) / (blur(wt, 1.2) + 1e-3)
    big = cv2.resize(sm, (len(xs) * step, len(ys) * step), interpolation=cv2.INTER_CUBIC)
    M = np.float32([[1, 0, -step / 2], [0, 1, -step / 2]])
    big = cv2.warpAffine(big, M, big.shape[::-1], borderMode=cv2.BORDER_REPLICATE)
    return big[:h, :W]


def gabor(n, th, per, mask):
    """Filter each pixel along its own ridge direction and spacing."""
    K = 24
    ti = np.round(th / (np.pi / K)).astype(int) % K
    fs = np.array([6.5, 7.6, 8.8, 10.2, 11.8])
    fi = np.abs(per[..., None] - fs).argmin(-1)
    out, k = np.zeros(n.shape, np.float32), 15
    yy, xx = np.mgrid[-k:k + 1, -k:k + 1].astype(np.float32)
    used = np.bincount((fi * K + ti)[mask], minlength=K * len(fs))
    for code in np.nonzero(used)[0]:
        f, t = fs[code // K], (code % K) * np.pi / K
        u = -xx * math.sin(t) + yy * math.cos(t)      # across the ridge
        v = xx * math.cos(t) + yy * math.sin(t)       # along the ridge
        g = np.exp(-u * u / (2 * (0.42 * f) ** 2) - v * v / (2 * (0.5 * f) ** 2)) * np.cos(2 * np.pi * u / f)
        env = np.exp(-u * u / (2 * (0.42 * f) ** 2) - v * v / (2 * (0.5 * f) ** 2))
        g -= env * g.sum() / env.sum()
        g /= np.abs(g).sum()
        sel = (fi * K + ti == code) & mask
        x, y, w, h = cv2.boundingRect(sel.astype(np.uint8))
        x0, y0 = max(x - k, 0), max(y - k, 0)              # keep the surroundings the filter needs
        w, h, x, y = x + w + k - x0, y + h + k - y0, x0, y0
        box = np.s_[y:y + h, x:x + w]
        out[box][sel[box]] = cv2.filter2D(n[box], cv2.CV_32F, g, borderType=cv2.BORDER_REFLECT)[sel[box]]
    return out


def clarity_map(e, n, coh):
    """0-1: how well the original pixels agree with a clean ridge pattern."""
    s = P * 1.1
    c = blur(e * n, s) / np.sqrt(blur(e * e, s) * blur(n * n, s) + 1e-9)
    return np.clip((c - 0.35) / 0.5, 0, 1) * np.clip((coh - 0.15) / 0.5, 0, 1)


# --------------------------------------------------------------------------- skeleton
N8 = [(-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1)]


def crossing_number(sk):
    p = np.pad(sk.astype(np.int8), 1)
    h, w = sk.shape
    ring = [p[1 + a:1 + a + h, 1 + b:1 + b + w] for a, b in N8]
    return sum(np.abs(ring[i] - ring[i - 1]) for i in range(8)) // 2 * sk


def clean_skeleton(sk, th):
    """Remove spurs, false bridges and specks; count small enclosures."""
    lakes = []
    for it in range(3):
        cn = crossing_number(sk)
        node = cv2.dilate((cn >= 3).astype(np.uint8), np.ones((3, 3), np.uint8))
        _, nl = cv2.connectedComponents(node, connectivity=8)
        seg = (sk & (node == 0)).astype(np.uint8)
        k, sl, st, cen = cv2.connectedComponentsWithStats(seg, connectivity=8)
        links, changed = {}, False
        for i in range(1, k):
            x, y, w, h, L = st[i]
            if L > 5 * P:
                continue
            y0, x0 = max(y - 1, 0), max(x - 1, 0)
            box = np.s_[y0:y + h + 1, x0:x + w + 1]
            me = (sl[box] == i).astype(np.uint8)
            touch = np.unique(nl[box][cv2.dilate(me, np.ones((3, 3), np.uint8)) > 0])
            touch = touch[touch > 0]
            kill = False
            if len(touch) == 0:
                kill = L < 0.7 * P
            elif len(touch) == 1:
                kill = L < 0.9 * P
            elif L < 1.2 * P:
                if max(w, h) > 1:
                    ys, xs = np.nonzero(me)
                    a = math.atan2(ys[-1] - ys[0], xs[-1] - xs[0]) if h >= w else \
                        math.atan2(ys[xs.argmax()] - ys[xs.argmin()], xs.max() - xs.min())
                    cy, cx = int(cen[i][1]), int(cen[i][0])
                    kill = abs(angdiff(a, th[cy, cx], np.pi)) > math.radians(42)
            if kill:
                sk[box][me > 0] = False
                changed = True
            elif len(touch) == 2:
                links.setdefault(tuple(touch), []).append((cen[i], int(L)))
        lakes = [np.mean([c for c, _ in v], axis=0) for v in links.values() if len(v) >= 2]
        if not changed:
            break
        sk = skeletonize(sk)
    return sk, lakes


def walk(sk, y, x, start, steps):
    """Follow a skeleton line from (y, x), first stepping to `start`."""
    prev, cur, path = {(y, x)}, start, [start]
    prev |= {(y + a, x + b) for a, b in N8}
    h, w = sk.shape
    for _ in range(steps - 1):
        nxt = [(cur[0] + a, cur[1] + b) for a, b in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1))]
        nxt = [q for q in nxt if 0 <= q[0] < h and 0 <= q[1] < w and sk[q] and q not in prev and q not in path]
        if not nxt:
            break
        cur = nxt[0]
        path.append(cur)
    return path


def branches(sk, y, x):
    """Image-axis angles of the lines leaving a skeleton point."""
    h, w = sk.shape
    ring = [(y + a, x + b) for a, b in N8]
    on = [0 <= a < h and 0 <= b < w and bool(sk[a, b]) for a, b in ring]
    out = []
    for i in range(8):
        if on[i] and not on[i - 1]:
            grp = [i]
            while on[(grp[-1] + 1) % 8] and len(grp) < 8:
                grp.append((grp[-1] + 1) % 8)
            s = next((g for g in grp if g % 2 == 1), grp[0])
            path = walk(sk, y, x, ring[s], int(P * 1.1))
            ey, ex = path[-1]
            out.append((math.atan2(ey - y, ex - x), len(path)))
    return out


def find_minutiae(sk, th, mask, clarity):
    edge = cv2.distanceTransform(np.pad(mask, 1).astype(np.uint8), cv2.DIST_L2, 5)[1:-1, 1:-1]
    cn = crossing_number(sk)
    cand = []
    for y, x in zip(*np.nonzero((cn == 1) | (cn >= 3))):
        if edge[y, x] < 1.4 * P:
            continue
        br = branches(sk, y, x)
        if cn[y, x] == 1:
            if not br:
                continue
            a, kind = br[0][0], "ending"
            # an ending must have print beyond it, otherwise the print just stops
            ty, tx = int(y - 2.2 * P * math.sin(a)), int(x - 2.2 * P * math.cos(a))
            if not (0 <= ty < sk.shape[0] and 0 <= tx < sk.shape[1] and mask[ty, tx]):
                continue
        else:
            if len(br) < 3:
                continue
            kind = "crossover" if len(br) > 3 else "bifurcation"
            an = [b[0] for b in br]
            i, j = min(((i, j) for i in range(len(an)) for j in range(i)),
                       key=lambda q: abs(angdiff(an[q[0]], an[q[1]])))
            a = an[j] + angdiff(an[i], an[j]) / 2
        # snap to the local ridge direction, keeping which way it points
        t = th[y, x]
        if abs(angdiff(t, a)) > np.pi / 2:
            t += np.pi
        cand.append(dict(x=int(x), y=int(y), type=kind, a=float(t % (2 * np.pi)),
                         q=float(clarity[y, x]), edge=float(edge[y, x])))

    # two endings that face each other across a small gap are one broken ridge;
    # two features almost on top of each other are nearly always noise
    drop = set()
    for i, m in enumerate(cand):
        for j in range(i):
            o = cand[j]
            dx, dy = o["x"] - m["x"], o["y"] - m["y"]
            d = math.hypot(dx, dy)
            if d > 1.7 * P:
                continue
            opposed = abs(angdiff(m["a"], o["a"])) > math.radians(140)
            if m["type"] == o["type"] == "ending" and opposed:
                away = abs(angdiff(math.atan2(dy, dx), m["a"])) > math.radians(125)
                if away or d < 0.9 * P:
                    drop |= {i, j}
            elif d < 0.8 * P:
                drop |= {i, j} if m["type"] == o["type"] else {i if m["q"] < o["q"] else j}
    keep = [m for i, m in enumerate(cand) if i not in drop]
    out = []
    for m in keep:
        near = sum(math.hypot(m["x"] - o["x"], m["y"] - o["y"]) < 2 * P for o in keep) - 1
        c = m["q"] * level(m["edge"], 0.6 * P, 2.5 * P) * (0.75 ** max(near - 1, 0))
        if c >= 0.22:
            m["conf"] = round(float(c), 2)
            out.append(m)
    return out


# Fitted on 240 artificially damaged scans whose undamaged versions show which points are
# real. For fingers left out of the fit, points rated 0.92+ were real 96% of the time and
# points rated 0.5 to 0.7 were real 60% of the time.
EVIDENCE = np.array([-3.53, .86, 2.71, .54, .96, .80, .44, -.57])


def rate_minutiae(minu, alt, n, sd, sk, mask, clarity):
    """Replace the raw score with evidence gathered around each point."""
    if not minu:
        return minu
    s = 1.5 * P
    line = sk.astype(np.float32)
    raw = blur(n, 1.0)
    inked = blur(line * (raw > .2), s) / (blur(line, s) + 1e-4)       # share of the line that is really inked
    strength = blur(sd, P) / np.median(sd[mask])
    for m in minu:
        y, x = m["y"], m["x"]
        near = [math.hypot(o["x"] - x, o["y"] - y) for o in minu if o is not m]
        keep = []
        for a in alt:
            d = [math.hypot(o["x"] - x, o["y"] - y) for o in a if abs(angdiff(o["a"], m["a"])) < .7]
            keep.append(math.exp(-(min(d) / P) ** 2) if d else 0.0)
        ink = float(inked[y, x])
        f = [min(float(strength[y, x]), 1.5), float(clarity[y, x]), min(m["edge"] / P, 5) / 5,
             min(min(near, default=99) / P, 4) / 4, keep[0], keep[1], max(.8 - ink, 0)]
        m["conf"] = round(float(1 / (1 + math.exp(-(EVIDENCE[0] + EVIDENCE[1:] @ f)))), 2)
        m["evidence"] = dict(ink=round(ink, 2), strength=round(f[0], 2), clarity=round(f[1], 2),
                             stability=round((keep[0] + keep[1]) / 2, 2))
    return [m for m in minu if m["conf"] >= .35]


PART_KINDS = ("spur", "bridge", "island", "dot", "enclosure")


def ridge_structures(sk, th, mask):
    """Small ridge shapes that examiners name separately, read from the cleaned lines."""
    edge = cv2.distanceTransform(np.pad(mask, 1).astype(np.uint8), cv2.DIST_L2, 5)[1:-1, 1:-1]
    cn = crossing_number(sk)
    node = cv2.dilate((cn >= 3).astype(np.uint8), np.ones((3, 3), np.uint8))
    _, nl = cv2.connectedComponents(node, connectivity=8)
    k, sl, st, cen = cv2.connectedComponentsWithStats((sk & (node == 0)).astype(np.uint8), connectivity=8)
    out = []
    for i in range(1, k):
        x, y, w, h, L = st[i]
        cx, cy = cen[i]
        if L > 3 * P or edge[int(cy), int(cx)] < 2 * P:
            continue
        y0, x0 = max(y - 1, 0), max(x - 1, 0)
        box = np.s_[y0:y + h + 1, x0:x + w + 1]
        me = (sl[box] == i).astype(np.uint8)
        t = np.unique(nl[box][cv2.dilate(me, np.ones((3, 3), np.uint8)) > 0])
        joined = int((t > 0).sum())
        if joined == 0:
            kind = "dot" if L < P else "island"
        elif joined == 1:
            kind = "spur" if L < 2.2 * P else None
        else:
            ys, xs = np.nonzero(me)
            ev, vec = np.linalg.eigh(np.cov(np.vstack([xs, ys])) if len(xs) > 2 else np.eye(2))
            lean = abs(angdiff(math.atan2(vec[1, 1], vec[0, 1]), th[int(cy), int(cx)], np.pi))
            # a bridge crosses the valley at a slant; along the ridge it is an enclosure's side
            kind = "bridge" if L < 2.5 * P and lean > math.radians(18) else None
        if kind:
            out.append(dict(kind=kind, x=float(cx), y=float(cy), length=float(L)))
    return out


def neighbour_counts(minu, i, binary, k=5):
    """Ridges between a point and its nearest neighbours, a signature that survives stretching."""
    m = minu[i]
    near = sorted((math.hypot(o["x"] - m["x"], o["y"] - m["y"]), j) for j, o in enumerate(minu) if j != i)[:k]
    return [dict(id=j + 1, ridges=ridge_count(binary, m, minu[j])) for _, j in near]


def trace(th, mask, x, y, a, steps, step=2.0):
    """Follow the ridge flow from a point. Returns the path, stopping at the edge of the print."""
    path = [(x, y)]
    h, w = mask.shape
    for _ in range(steps):
        i, j = int(round(y)), int(round(x))
        if not (0 <= i < h and 0 <= j < w and mask[i, j]):
            break
        t = th[i, j]
        a = t if abs(angdiff(t, a)) < np.pi / 2 else t + np.pi
        x, y = x + step * math.cos(a), y + step * math.sin(a)
        path.append((x, y))
    return np.array(path)


def whorl_details(cores, deltas, th, mask, binary):
    """Whorl subtype and ridge tracing, as far as the visible area allows."""
    out = dict(subtype=None, subtype_reason=None, tracing=None)
    if not cores:
        out["subtype_reason"] = "The center is not in view, so the subtype cannot be told."
        return out
    a, b = cores[0], cores[-1]
    if any(q.get("mixed") for q in cores):
        out.update(subtype="Accidental whorl", subtype_reason="It combines separate patterns, with more cores or deltas than a single pattern has.")
        return out
    cx, cy = (a["x"] + b["x"]) / 2, (a["y"] + b["y"]) / 2
    apart = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
    if len(cores) == 2 and apart > 4 * P:
        # in a double loop the ridges between the cores cut across the line joining them
        t = np.linspace(.35, .65, 7)
        xs, ys = (a["x"] + t * (b["x"] - a["x"])).astype(int), (a["y"] + t * (b["y"] - a["y"])).astype(int)
        flow = np.angle(np.exp(2j * th[ys, xs]).sum()) / 2
        lean = math.degrees(abs(angdiff(flow, math.atan2(b["y"] - a["y"], b["x"] - a["x"]), np.pi)))
        if lean > 28:
            out.update(subtype="Double loop", subtype_reason=f"Ridges between the two cores run at {lean:.0f} degrees to the line joining them, as in two interlocking loops.")
    if len(deltas) == 2:
        L, R = sorted(deltas, key=lambda d: d["x"])
        if not out["subtype"]:
            circles = False
            for t in np.linspace(.12, .88, 25):
                x, y = L["x"] + t * (R["x"] - L["x"]), L["y"] + t * (R["y"] - L["y"])
                q = trace(th, mask, x, y, 0.0, 900)
                turn = np.unwrap(np.arctan2(q[:, 1] - cy, q[:, 0] - cx))
                circles |= bool(np.ptp(turn) > math.radians(330))
            out.update(subtype="Plain whorl", subtype_reason="A ridge that circles the center crosses the line between the deltas.") if circles else \
                out.update(subtype="Central pocket loop", subtype_reason="No ridge that circles the center reaches the line between the deltas.")
        q = trace(th, mask, L["x"], L["y"] + 1.5 * P, 0.0, 900)
        near = np.abs(q[:, 0] - R["x"])
        if len(q) > 5 and near.min() < 2 * P:
            e = q[near.argmin()]
            c = ridge_count(binary, dict(x=e[0], y=e[1]), R)
            out["tracing"] = "meeting" if c <= 2 else ("inner" if e[1] < R["y"] else "outer")
            out["tracing_ridges"] = c
    elif not out["subtype"]:
        out["subtype_reason"] = "The subtype needs both deltas in view. More images of the same finger may add them."
    return out


def find_pores(gray, A, binary, th, mask, clarity, inverted):
    """Sweat pores and the outline of ridges. Only meaningful from about 900 ppi.

    Sizes are returned in ridge spacings; measure() turns them into micrometres.
    """
    z = 2.2                                              # look at 20 px per ridge spacing
    M = np.diag([z, z, 1.0]) @ A
    size = (int(mask.shape[1] * z), int(mask.shape[0] * z))
    s = math.sqrt(abs(np.linalg.det(A[:2, :2]))) * z
    src = blur(gray, .45 / s) if s < .8 else gray.astype(np.float32)
    g = cv2.warpAffine(src, M[:2], size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    g = 255 - g if inverted else g
    big = lambda a: cv2.resize(np.asarray(a, np.float32), size, interpolation=cv2.INTER_LINEAR)
    S = P * z
    ridge = big(binary) > .5
    ok = (big(clarity) > .5) & (big(cv2.erode(mask.astype(np.uint8), disk(P))) > .5)
    depth = cv2.distanceTransform(ridge.astype(np.uint8), cv2.DIST_L2, 5)
    # local brightness of ridge and valley, from places well inside each
    level = lambda m: blur(g * m, S * .8) / (blur(m.astype(np.float32), S * .8) + 1e-3)
    dark, pale = level(depth > .22 * S), level(cv2.distanceTransform((~ridge).astype(np.uint8), cv2.DIST_L2, 5) > .12 * S)
    f = np.clip((g - dark) / np.maximum(pale - dark, 8), -.5, 1.5)            # 0 = ridge, 1 = valley
    f = blur(f, .7)
    dog = blur(f, 1.1) - blur(f, 3.4)
    peak = (f == cv2.dilate(f, disk(3))) & ok & (depth > .07 * S) & (dog > .06)
    base = cv2.morphologyEx(f, cv2.MORPH_OPEN, disk(.24 * S))                 # the ridge without its pores
    y, x = np.nonzero(peak & (f - base > .22))
    order = np.argsort(-(f - base)[y, x])
    taken, pores = np.zeros(f.shape, bool), []
    r = int(.38 * S)
    far = cv2.erode((~ridge).astype(np.uint8), disk(1)) > 0                  # valley, a little away from the edge
    for i in order[:6000]:
        py, px = int(y[i]), int(x[i])
        if taken[py, px]:
            continue
        box = np.s_[max(py - r, 0):py + r + 1, max(px - r, 0):px + r + 1]
        cy, cx = py - box[0].start, px - box[1].start
        half = (f[py, px] + base[py, px]) / 2
        _, lab = cv2.connectedComponents((f[box] > half).astype(np.uint8), connectivity=4)
        blob = lab == lab[cy, cx]
        inside = blob & ridge[box]
        area = float(inside.sum())
        if area < 3 or area > .16 * S * S:
            continue
        # an open pore runs into the valley beside it; a closed one is surrounded by ridge
        # so a clear channel, nearly as pale as the pore itself, must lead there
        _, lab = cv2.connectedComponents((f[box] > base[py, px] + .8 * (f[py, px] - base[py, px])).astype(np.uint8), connectivity=4)
        is_open = bool(((lab == lab[cy, cx]) & far[box]).any())
        taken[box] |= cv2.dilate(blob.astype(np.uint8), disk(1)) > 0
        pores.append((px / z, py / z, 2 * math.sqrt(area / math.pi) / S, is_open))
        if len(pores) >= 4000:
            break
    # distance to the next pore along the same ridge
    gaps = []
    if len(pores) > 2:
        xy = np.array([q[:2] for q in pores])
        t = th[np.clip(xy[:, 1].astype(int), 0, th.shape[0] - 1), np.clip(xy[:, 0].astype(int), 0, th.shape[1] - 1)]
        for i in range(len(xy)):
            d = xy - xy[i]
            u, v = d @ [math.cos(t[i]), math.sin(t[i])], d @ [-math.sin(t[i]), math.cos(t[i])]
            ahead = u[(u > .15 * P) & (np.abs(v) < .35 * P + .12 * u) & (u < 4 * P)]
            if len(ahead):
                gaps.append(float(ahead.min()) / P)
    # how ragged ridge edges are: true outline against the smoothed outline
    outline = (f < .5) & ok
    fine = cv2.Canny((outline * 255).astype(np.uint8), 50, 150) > 0
    line = cv2.distanceTransform((~(cv2.Canny((ridge * 255).astype(np.uint8), 50, 150) > 0)).astype(np.uint8), cv2.DIST_L2, 5)
    off = line[fine & ok & (line < .3 * S)]
    rough = float(np.sqrt(np.mean(off ** 2))) / S if len(off) > 200 else None
    sk = skeletonize(binary) & (clarity > .5) & mask
    dist = cv2.distanceTransform(binary.astype(np.uint8), cv2.DIST_L2, 5)
    w = 2 * dist[sk] / P if sk.any() else np.array([0.5])
    length = float(sk.sum()) * 1.12 / P
    return dict(count=len(pores), per_10_ridge_spacings=round(len(pores) / max(length, 1) * 10, 1),
                open_share=round(float(np.mean([q[3] for q in pores])), 2) if pores else None,
                size=round(float(np.median([q[2] for q in pores])), 3) if pores else None,
                size_range=[round(float(v), 3) for v in np.percentile([q[2] for q in pores], [10, 90])] if pores else None,
                gap=round(float(np.median(gaps)), 2) if len(gaps) > 5 else None,
                edge_roughness=round(rough, 3) if rough is not None else None,
                width_variation=round(float(np.std(w) / max(np.mean(w), 1e-3)), 2),
                view=[[round(q[0], 1), round(q[1], 1), int(q[3])] for q in pores])


def find_creases(n, th, mask, clarity):
    """Pale lines that cut across the ridges: skin creases, scars or cuts."""
    k = int(3 * P)
    yy, xx = np.mgrid[-k:k + 1, -k:k + 1].astype(np.float32)
    s = np.clip(blur(n, 1.0), -1.2, 1.2)
    best, ang = np.full(n.shape, -9, np.float32), np.zeros(n.shape, np.float32)
    for t in np.arange(24) * np.pi / 24:
        u, v = -xx * math.sin(t) + yy * math.cos(t), xx * math.cos(t) + yy * math.sin(t)
        line = np.exp(-u * u / (2 * 1.5 ** 2) - v * v / (2 * (1.1 * P) ** 2))
        side = np.exp(-(np.abs(u) - 6) ** 2 / (2 * 2.0 ** 2) - v * v / (2 * (1.1 * P) ** 2))
        q = cv2.filter2D(s, cv2.CV_32F, side / side.sum() - line / line.sum(), borderType=cv2.BORDER_REFLECT)
        q = np.where(np.abs(angdiff(th, t, np.pi)) > math.radians(32), q, -9)
        ang = np.where(q > best, t, ang)
        best = np.maximum(best, q)
    inner = cv2.erode(mask.astype(np.uint8), disk(2 * P), borderType=cv2.BORDER_CONSTANT, borderValue=0) > 0
    m = ((best > .42) & inner).astype(np.uint8)
    out, (c, lab, st, _) = [], cv2.connectedComponentsWithStats(m, connectivity=8)
    for i in range(1, c):
        if st[i, cv2.CC_STAT_AREA] < 3 * P:
            continue
        y, x = np.nonzero(lab == i)
        ev, vec = np.linalg.eigh(np.cov(np.vstack([x, y])) + np.eye(2) * 1e-6)
        vx, vy = vec[:, 1]
        a = (x - x.mean()) * vx + (y - y.mean()) * vy
        L = float(np.ptp(a)) + P
        if L > 7.5 * P and ev[1] > 9 * ev[0]:
            out.append(dict(length=L, x1=float(x.mean() + a.min() * vx), y1=float(y.mean() + a.min() * vy),
                            x2=float(x.mean() + a.max() * vx), y2=float(y.mean() + a.max() * vy)))
    return sorted(out, key=lambda q: -q["length"])[:12]


def curvature_map(C, S, mask):
    """How sharply ridges bend: 1 / radius, in units of one ridge spacing."""
    c, s = blur(C * mask, P * .8), blur(S * mask, P * .8)
    q = np.hypot(c, s) + 1e-3
    c, s = c / q, s / q
    dx = np.hypot(cv2.Sobel(c, cv2.CV_32F, 1, 0), cv2.Sobel(s, cv2.CV_32F, 1, 0)) / 16
    dy = np.hypot(cv2.Sobel(c, cv2.CV_32F, 0, 1), cv2.Sobel(s, cv2.CV_32F, 0, 1)) / 16
    th = np.arctan2(s, c) / 2 + np.pi / 2
    return np.minimum(np.hypot(dx * np.cos(th), dy * np.sin(th)) * P, .5) * mask


# --------------------------------------------------------------------------- cores, deltas, pattern
def singular_points(C, S, mask):
    """Cores and deltas, from how far the direction turns around each point."""
    edge = cv2.distanceTransform(np.pad(mask, 1).astype(np.uint8), cv2.DIST_L2, 5)[1:-1, 1:-1]
    amp = np.hypot(C, S)
    C0, S0 = C * mask, S * mask
    crowd = []
    for sig in (1.0, 1.5, 2.2, 3.0):
        c, s = blur(C0, sig * P), blur(S0, sig * P)
        t = np.arctan2(s, c)
        R, tot = P * 1.0, np.zeros_like(t)
        ang = np.linspace(0, 2 * np.pi, 17)
        sh = [cv2.warpAffine(np.dstack([c, s]), np.float32([[1, 0, -R * math.cos(a)], [0, 1, -R * math.sin(a)]]),
                             t.shape[::-1], borderMode=cv2.BORDER_REPLICATE) for a in ang]
        an = [np.arctan2(q[..., 1], q[..., 0]) for q in sh]
        for i in range(16):
            tot += angdiff(an[i + 1], an[i])
        idx = tot / (4 * np.pi)
        pts = []
        for lo, hi, kind, lim in ((0.4, 0.6, "core", 2.1), (0.9, 1.1, "double", 2.1), (-0.6, -0.4, "delta", 1.5)):
            m = ((idx > lo) & (idx < hi) & (edge > lim * P)).astype(np.uint8)
            k, _, st, cen = cv2.connectedComponentsWithStats(m)
            for i in range(1, k):
                if st[i, cv2.CC_STAT_AREA] > 0.5 * P * P:
                    pts.append([kind, float(cen[i][0]), float(cen[i][1]), int(st[i, cv2.CC_STAT_AREA])])
        dbl = [p for p in pts if p[0] == "double"]
        pts = [p for p in pts if p[0] != "double"]
        for d in dbl:                       # two cores too close to separate
            pts = [p for p in pts if p[0] == "delta" or math.hypot(p[1] - d[1], p[2] - d[2]) > 2.5 * P]
            pts += [["core", d[1], d[2] - P / 2, d[3]], ["core", d[1], d[2] + P / 2, d[3]]]
        # a core and a delta right next to each other cancel out: a direction glitch
        while True:
            pair = [(math.hypot(a[1] - b[1], a[2] - b[2]), a, b) for a in pts for b in pts
                    if a[0] == "core" and b[0] == "delta"]
            pair = [q for q in pair if q[0] < 3.2 * P]
            if not pair:
                break
            _, a, b = min(pair, key=lambda q: q[0])
            pts.remove(a)
            pts.remove(b)
        cores = [p for p in pts if p[0] == "core"]
        deltas = [p for p in pts if p[0] == "delta"]
        crowd.append((len(cores), len(deltas), list(pts)))
        if len(cores) <= 2 and len(deltas) <= 2:
            break
    # a third core or delta, well apart from the others, that survives extra smoothing
    many = [c for c in crowd if max(c[:2]) >= 3 and c[0] >= 2 and
            all(math.hypot(p[1] - q[1], p[2] - q[2]) > 4 * P for i, p in enumerate(c[2]) for q in c[2][:i])]
    mixed = len(many) >= 3
    if mixed:
        cores, deltas = ([p for p in many[0][2] if p[0] == k] for k in ("core", "delta"))
    f = lambda L: [dict(x=p[1], y=p[2]) for p in sorted(L, key=lambda p: p[2])][:4 if mixed else 2]
    cores, deltas = f(cores), f(deltas)
    th = (np.arctan2(S, C) / 2 + np.pi / 2)
    for q in cores:
        q["open"] = opening(q, th, mask)
    if len(cores) == 2:                     # a second core at the very edge is not trusted
        far = [q for q in cores if edge[int(q["y"]), int(q["x"])] > 3.3 * P]
        cores = far if len(far) == 1 else cores
    if len(cores) == 2 and len(deltas) < 2:  # the two cores of a whorl usually open towards each other
        a, b = cores
        if math.hypot(b["x"] - a["x"], b["y"] - a["y"]) > 2.5 * P:
            v = math.atan2(b["y"] - a["y"], b["x"] - a["x"])
            if math.cos(a["open"] - v) + math.cos(b["open"] - v - np.pi) < 0:
                e = lambda q: edge[int(q["y"]), int(q["x"])]
                cores = [max(cores, key=e)]  # if not, and no pair of deltas backs them up, one is false
    if mixed:
        cores[0]["mixed"] = True
    return cores, deltas


def opening(core, th, mask):
    """Direction (image axes) in which the ridges leave a core, i.e. where a loop opens."""
    f = np.repeat(np.arange(0, 2 * np.pi, .15), 4)
    d = np.tile([1.4 * P, 2 * P, 2.6 * P, 3.2 * P], len(f) // 4)
    x, y = (core["x"] + d * np.cos(f)).astype(int), (core["y"] + d * np.sin(f)).astype(int)
    ok = (x >= 0) & (y >= 0) & (x < mask.shape[1]) & (y < mask.shape[0])
    ok[ok] = mask[y[ok], x[ok]]
    z = np.exp(1j * (2 * th[y[ok], x[ok]] - f[ok]))
    return float(np.angle(z.sum()))


def finger_down(cores, deltas):
    """Direction of the finger base (image axes) and whether deltas back it up."""
    if not cores:
        return None, False
    if deltas:
        cx, cy = np.mean([c["x"] for c in cores]), np.mean([c["y"] for c in cores])
        z = sum(np.exp(1j * math.atan2(d["y"] - cy, d["x"] - cx)) for d in deltas)
        if len(cores) == 1:
            z = z / abs(z) + np.exp(1j * cores[0]["open"])
        elif len(deltas) == 1:
            return None, False              # one delta sits off to a side
        return (float(np.angle(z)), True) if abs(z) > .5 else (None, False)
    return (cores[0]["open"], False) if len(cores) == 1 else (None, False)


PATTERNS = ("Arch", "Tented arch", "Loop, opening left", "Loop, opening right", "Whorl")
_MODEL = json.loads(Path(__file__).with_name("pattern_model.json").read_text()) if Path(__file__).with_name("pattern_model.json").exists() else None


def bend_of(th, mask):
    """How the ridges bend from one side of the print to the other, in degrees.

    Returns (bend, direction). Positive bend means they rise and fall like an arch.
    Straight parallel lines such as text give about 0.
    """
    z = np.exp(2j * th[mask]).mean()
    d = float(np.angle(z) / 2)                            # overall direction, within 90 degrees of level
    y, x = np.nonzero(mask)
    cx, cy = x.mean(), y.mean()
    u = (x - cx) * math.cos(d) + (y - cy) * math.sin(d)
    v = -(x - cx) * math.sin(d) + (y - cy) * math.cos(d)
    a = np.degrees(angdiff(th[mask], d, np.pi))           # image axes: positive = falling to the right
    best = 0.0
    for lo in np.percentile(v, [0, 20, 40, 60]):
        m = (v >= lo) & (v < lo + .3 * np.ptp(v))
        if m.sum() < 30 * P:
            continue
        q = np.percentile(u[m], [8, 36, 64, 92])
        left, right = m & (u > q[0]) & (u < q[1]), m & (u > q[2]) & (u < q[3])
        if left.sum() > 5 * P and right.sum() > 5 * P:
            k = float(np.median(a[right]) - np.median(a[left]))
            best = k if abs(k) > abs(best) else best
    return best, d


def pattern_evidence(cores, deltas, th, mask):
    """The measurements the pattern decision rests on: (situation, numbers)."""
    h, w = mask.shape
    wrap = lambda a: math.degrees(angdiff(a, 0))
    bend, d = bend_of(th, mask)
    t = th[mask]
    steep = float((np.abs(angdiff(t, np.pi / 2, np.pi)) < math.radians(20)).mean())
    straight = float(abs(np.exp(2j * t).mean()))
    ys, xs = np.nonzero(mask)
    base = [steep * 4, straight, min(abs(bend) / 60, 2), np.ptp(ys) / P / 40, np.ptp(xs) / P / 30]

    def reach(x, y, a):
        """How far the print stays visible from a point, in ridge spacings."""
        for k in range(1, 60):
            i, j = int(y + k * P * math.sin(a)), int(x + k * P * math.cos(a))
            if not (0 <= i < h and 0 <= j < w and mask[i, j]):
                return k
        return 60

    if cores:
        c = cores[0] if len(cores) == 1 else dict(cores[0], x=np.mean([q["x"] for q in cores]), y=np.mean([q["y"] for q in cores]))
        o = c["open"]
        # do ridges circle the core on its open side too?
        f = np.repeat(np.linspace(-1.2, 1.2, 25), 6) + o
        r = np.tile(np.linspace(3, 9, 6) * P, 25)
        x, y = (c["x"] + r * np.cos(f)).astype(int), (c["y"] + r * np.sin(f)).astype(int)
        ok = (x >= 0) & (y >= 0) & (x < w) & (y < h)
        ok[ok] = mask[y[ok], x[ok]]
        around = float(-np.cos(2 * (th[y[ok], x[ok]] - f[ok])).mean()) if ok.sum() > 20 else 0.0
        base += [around, reach(c["x"], c["y"], o) / 20, reach(c["x"], c["y"], o - 1.2) / 20, reach(c["x"], c["y"], o + 1.2) / 20]
    if len(cores) == 1 and len(deltas) == 1:
        e = deltas[0]
        dx, dy = e["x"] - c["x"], e["y"] - c["y"]
        turn = wrap(math.atan2(dy, dx) - c["open"])
        far = math.hypot(dx, dy) / P / 15
        return "core+delta", base + [math.tanh(turn / 12), math.tanh(turn / 40), math.exp(-(turn / 12) ** 2), math.exp(-(turn / 25) ** 2), far,
                                     math.exp(-(turn / 12) ** 2) * far]
    if len(cores) == 1 and not deltas:
        lean = wrap(np.pi / 2 - c["open"])                # 0 = straight down, positive = to the right
        return "core", base + [math.tanh(lean / 8), math.tanh(lean / 25), math.exp(-(lean / 8) ** 2), math.exp(-(lean / 20) ** 2)]
    if cores:
        return "cores", base + [len(deltas) / 2, len(cores) / 2]
    side = np.mean([e["x"] for e in deltas]) - xs.mean() if deltas else 0
    tip = deltas[0]["y"] - ys.mean() if deltas else 0
    return "none", base + [len(deltas), math.tanh(side / (6 * P)), math.exp(-(side / (5 * P)) ** 2) * len(deltas), tip / P / 20]


def classify(cores, deltas, th, mask):
    """Chance of each pattern, the most likely one, and a plain-language reason."""
    where, x = pattern_evidence(cores, deltas, th, mask)
    m = _MODEL[where]
    z = np.array(m["w"]) @ np.r_[1, (np.array(x) - m["mean"]) / m["std"]]
    p = np.exp(z - z.max())
    p /= p.sum()
    order = np.argsort(-p)
    chances = [dict(name=PATTERNS[i], chance=round(float(p[i]), 2)) for i in order if p[i] >= .03]
    name, top = PATTERNS[order[0]], float(p[order[0]])
    words = ("no", "one", "two", "three", "four")
    count = lambda L, k: f"{words[len(L)]} {k}{'s' if len(L) > 1 else ''}"
    seen = count(cores, "core") + " and " + count(deltas, "delta")
    why = f"The visible area shows {seen}."
    if name == "Whorl":
        why += " Ridges circle around the center."
    elif name == "Arch":
        why += " Ridges cross from side to side and rise in the middle."
    elif name == "Tented arch":
        why += " The ridges below the center stand almost upright."
    else:
        why += f" Ridges turn around the core and leave to the {name.split()[-1]}."
    if len(deltas) < {"Whorl": 2, "Arch": 0}.get(name, 1):
        why += " A larger area could show the missing delta and settle it." if top < .85 else ""
    loops = float(p[2] + p[3])
    if top < .65 and loops > .75 and name.startswith("Loop"):
        return dict(name="Loop, side unclear", confidence="high" if loops >= .85 else "medium", chances=chances,
                    reason=f"The visible area shows {seen}. Ridges turn around the core, but too little is visible to tell which side they leave on.")
    if top < .5:
        return dict(name="Undetermined", confidence="low", chances=chances, reason=why + " That fits several patterns.")
    if name == "Whorl" and any(q.get("mixed") for q in cores):
        return dict(name="Whorl", confidence="medium", chances=chances, accidental=True, reason=why)
    return dict(name=name, confidence="high" if top >= .85 else "medium" if top >= .65 else "low", chances=chances, reason=why)


def ridge_count(binary, a, b):
    """Ridges crossed by a straight line between two points, ends excluded."""
    n = int(math.hypot(a["x"] - b["x"], a["y"] - b["y"]) * 2)
    if n < 2 * P:
        return 0
    xs = np.linspace(a["x"], b["x"], n)
    ys = np.linspace(a["y"], b["y"], n)
    v = cv2.remap(binary.astype(np.float32), xs[None].astype(np.float32), ys[None].astype(np.float32),
                  cv2.INTER_LINEAR)[0] > 0.5
    runs = int(np.sum(v[1:] & ~v[:-1])) + int(v[0])
    return max(runs - int(v[0]) - int(v[-1]), 0)


# --------------------------------------------------------------------------- capture quality
def capture_quality(g, e, mask, clarity, original, A):
    """Contrast, sharpness, noise, lighting and ink, measured inside the print."""
    v = g.astype(np.float32)
    lo, hi = cv2.erode(blur(v, .7), disk(P * .6)), cv2.dilate(blur(v, .7), disk(P * .6))
    # ridge height: the part of the brightness variation that follows the clean pattern
    x = v - blur(v, P * 1.3)
    amp = np.abs(blur(e * x, P)) / np.sqrt(blur(e * e, P) + 1e-6) * 2.83
    contrast = float(np.median(amp[mask])) / 255
    # noise is read from the untouched image, because rescaling hides it
    o = original.astype(np.float32)
    om = cv2.warpAffine(mask.astype(np.uint8), A[:2], o.shape[::-1], flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP) > 0
    lap = cv2.filter2D(o, cv2.CV_32F, np.float32([[1, -2, 1], [-2, 4, -2], [1, -2, 1]]))
    noise = float(np.median(np.abs(lap[om]))) * 1.4826 / 6 * min(1.0, abs(np.linalg.det(A[:2, :2])) ** .5)
    # sharpness: steepness of ridge edges relative to the ridge height
    gx, gy = cv2.Sobel(v, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(v, cv2.CV_32F, 0, 1) / 8
    slope = np.hypot(gx, gy)[mask] / np.maximum((hi - lo)[mask], 8)
    sharp = float(np.percentile(slope, 85))
    bg = blur(v * mask, 3 * P) / (blur(mask.astype(np.float32), 3 * P) + 1e-3)
    lighting = float(np.std(bg[mask])) / 255
    dark = v < (hi + lo) / 2
    good = mask & (clarity > .3)
    ink = float(dark[good].mean()) if good.sum() > 200 else 0.5
    return dict(contrast=contrast, noise=noise / max(contrast * 255, 4), sharp=sharp, lighting=lighting, ink=ink)


# --------------------------------------------------------------------------- main entry point
@dataclass
class Result:
    report: dict
    images: dict         # name -> uint8 image (gray or BGR), all the same size
    features: dict       # what compare() needs
    guess: tuple | None = None


@dataclass
class Prepared:
    """A print at standard scale, ready to be measured. One image or several merged."""
    g: np.ndarray            # gray picture, ridges dark
    n: np.ndarray            # evened-out picture, ridges positive
    sd: np.ndarray           # local ridge strength
    mask: np.ndarray         # usable area
    A: np.ndarray            # source px -> working px
    gray: np.ndarray         # source picture (for noise and area share)
    meta: dict
    inverted: bool = False
    polarity: str = "auto"
    tilt: float = 0.0
    elong: float = 1.0
    turned: float = 0.0
    quarter_turns: int = 0
    ppi: float | None = None
    guess: tuple | None = None     # likely range of ppi, if ppi is only a guess
    can_turn: bool = False


def analyse(data: bytes, filename="", polarity="auto", straighten=True, ppi=None, guess=None) -> Result:
    """polarity: auto | dark | light (the colour of the ridges). ppi: scan resolution if known.
    guess: (low, high) if ppi is only an estimate."""
    p = prepare(data, filename, polarity, straighten, ppi)
    p.guess = guess
    out = measure(p)
    if isinstance(out, int):                             # sideways or upside down: turn and repeat
        p = prepare(data, filename, polarity, straighten, ppi, out)
        p.guess = guess
        out = measure(p)
    return out


def prepare(data, filename, polarity, straighten, ppi, _quarter_turns=0) -> Prepared:
    gray, meta = load_image(data, filename)
    A = np.eye(3)                                        # original px -> working px

    def apply(img, M, size, border=255):
        nonlocal A
        A = np.vstack([M, [0, 0, 1]]) @ A
        return cv2.warpAffine(img, M, size, flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=border)

    def scale(img, s, border):
        nonlocal A
        if abs(s - 1) < 0.02:
            return img
        size = (max(int(round(img.shape[1] * s)), 32), max(int(round(img.shape[0] * s)), 32))
        A = np.diag([size[0] / img.shape[1], size[1] / img.shape[0], 1]) @ A
        return cv2.resize(img, size, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)

    work = gray
    for _ in range(_quarter_turns):                      # clockwise, decided by a first run
        A = np.array([[0, -1, work.shape[0] - 1], [1, 0, 0], [0, 0, 1.0]]) @ A
        work = np.ascontiguousarray(np.rot90(work, -1))
    rim = np.concatenate([gray[0], gray[-1], gray[:, 0], gray[:, -1]])
    border = int(np.median(rim))
    g = scale(work, min(1.0, 1600 / max(gray.shape)), border)
    for i in range(2):                                   # the second pass corrects the first
        per, score = ridge_spacing(g)
        if per is None or score < 0.12:
            raise AnalysisError("No fingerprint ridge pattern was found. Crop the image to the fingertip and check that the ridges are visible.")
        s = min(P / per, MAX_WORK / max(g.shape))
        g = scale(g, s, border)
        if abs(s - 1) < 0.08:
            break

    n, sd = normalise(g)
    pad = flat_padding(g)
    mask = segment(n, sd, pad)
    if mask.sum() < (7 * P) ** 2:
        raise AnalysisError("Ridges were found, but the clear area is too small to analyse. Try a sharper or larger image.")
    tilt, elong = tilt_of(mask)
    touches = np.mean([mask[2].mean(), mask[-3].mean(), mask[:, 2].mean(), mask[:, -3].mean()])
    turned = 0.0
    if straighten and elong > 1.18 and 4 < abs(tilt) and touches < 0.35:
        h, w = g.shape
        M = cv2.getRotationMatrix2D((w / 2, h / 2), tilt, 1.0)
        nw, nh = int(abs(M[0, 0]) * w + abs(M[0, 1]) * h), int(abs(M[0, 1]) * w + abs(M[0, 0]) * h)
        M[:, 2] += [(nw - w) / 2, (nh - h) / 2]
        inside = cv2.warpAffine(np.full(g.shape, 1, np.uint8), M, (nw, nh))
        g = apply(g, M, (nw, nh), border)
        turned = tilt
        n, sd = normalise(g)
        outside = cv2.erode(inside, disk(P * 1.3), borderType=cv2.BORDER_CONSTANT, borderValue=1) == 0
        pad = flat_padding(g) | (inside == 0)
        mask = segment(n, sd, pad) & ~outside

    # crop to the print so that everything after this is faster and easier to see
    y, x = np.nonzero(mask)
    if len(y) < (7 * P) ** 2:
        raise AnalysisError("The clear area is too small to analyse. Try a sharper or larger image.")
    y0, y1 = max(y.min() - 14, 0), min(y.max() + 15, g.shape[0])
    x0, x1 = max(x.min() - 14, 0), min(x.max() + 15, g.shape[1])
    whole = mask
    inverted = is_inverted(g, whole, pad) if polarity == "auto" else polarity == "light"
    g, n, sd, mask = (np.ascontiguousarray(a[y0:y1, x0:x1]) for a in (g, n, sd, mask))
    A = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1.0]]) @ A
    if inverted:
        g, n = 255 - g, -n

    return Prepared(g, n, sd, mask, A, gray, meta, inverted, polarity, tilt, elong, turned, _quarter_turns, ppi,
                    can_turn=straighten and not _quarter_turns)


def measure(p: Prepared):
    """Everything after preparation. Returns a Result, or the quarter turns still needed."""
    g, n, sd, mask, A, gray, meta = p.g, p.n, p.sd, p.mask, p.A, p.gray, p.meta
    H0, W0 = gray.shape
    # enhance twice: the second pass uses directions measured on the cleaned image
    th, coh, C, S = direction_map(n)
    per = spacing_map(n, mask)
    e = first = gabor(n, th, per, mask)
    e = e / (np.sqrt(blur(e * e, P * 2)) + 0.02)
    mix = 0.5 * n + 0.5 * np.clip(e, -2, 2)
    th, _, C, S = direction_map(mix)
    e = gabor(mix, th, per, mask)
    clarity = clarity_map(e, n, coh) * mask
    if clarity[mask].mean() < 0.12:
        raise AnalysisError("The ridges are too unclear to analyse reliably. Try a sharper image with more contrast.")

    b = (e > 0) & mask
    b = _drop_small(b, 2.2 * P)
    b = ~_drop_small(~b, 0.35 * P * P)
    sk, lakes = clean_skeleton(skeletonize(b), th)
    minu = find_minutiae(sk, th, mask, clarity)
    # two lighter-touch versions of the same print: real features survive the change of settings
    alt = []
    for v in (first, gabor(0.8 * n + 0.2 * mix, th, per, mask)):
        vb = ~_drop_small(~_drop_small((v > 0) & mask, 2.2 * P), 0.35 * P * P)
        vs, _ = clean_skeleton(skeletonize(vb), th)
        alt.append(find_minutiae(vs, th, mask, clarity))
    minu = rate_minutiae(minu, alt, n, sd, sk, mask, clarity)
    cores, deltas = singular_points(C, S, mask)
    if p.can_turn:
        down, sure = finger_down(cores, deltas)
        off = math.degrees(angdiff(np.pi / 2, down)) if down is not None else 0
        k = round(off / 90) % 4 if sure and abs(off) > 62 else 2 if abs(off) > 115 else 0
        if not cores and not deltas:         # an arch: its ridges are level and bulge towards the fingertip
            bend, d = bend_of(th, mask)
            if abs(bend) > 14:
                up = d - np.pi / 2 if bend > 0 else d + np.pi / 2
                k = round(math.degrees(angdiff(-np.pi / 2, up)) / 90) % 4
        if k:
            return k
    pattern = classify(cores, deltas, th, mask)
    straight = abs(np.exp(2j * th[mask]).mean())         # 1 = all lines parallel
    warnings = []
    good = float((clarity > 0.5)[mask].mean())
    if good < .4:
        warnings.append("Most of this image is too unclear to trust, or the lines found may not be a fingerprint. Crop to the print and treat every result as uncertain.")
        if pattern["name"] != "Undetermined":
            pattern = dict(name="Undetermined", confidence="low", chances=[], reason="Too little of the ridge pattern is clear.")
    if straight > .75 and not cores and not deltas and abs(bend_of(th, mask)[0]) < 14:
        warnings.append("The lines found are almost straight and parallel. This may be text or texture rather than a fingerprint, or only a small part of one.")
        pattern = dict(name="Undetermined", confidence="low", chances=[], reason="The lines do not bend the way a full fingerprint does.")
    if len(minu) < 8:
        warnings.append("Very few minutiae could be read. Try a sharper or larger image.")
    parts = ridge_structures(sk, th, mask)
    edge = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)
    lakes = [c for c in lakes if edge[int(c[1]), int(c[0])] > 1.4 * P]

    parts += [dict(kind="enclosure", x=float(c[0]), y=float(c[1]), length=0.0) for c in lakes]
    creases = find_creases(n, th, mask, clarity)
    if pattern["name"] == "Whorl":
        pattern.update(whorl_details(cores, deltas, th, mask, b))
    curve = curvature_map(C, S, mask)
    on_crease = lambda m: any(_near_line(m["x"], m["y"], q) < 1.1 * P for q in creases)

    # ---- measurements
    to_orig = np.linalg.inv(A)
    sc = math.sqrt(abs(np.linalg.det(A[:2, :2])))        # working px per original px
    spacing_px = float(np.median(per[mask])) / sc
    # ridge density as the studies count it: above the core, where ridges run evenly
    yy = np.mgrid[0:mask.shape[0], 0:mask.shape[1]][0]
    top = min(c["y"] for c in cores) if cores else np.percentile(np.nonzero(mask)[0], 50)
    upper = mask & (yy < top - 2 * P) & (clarity > .4)
    enough = upper.sum() > (8 * P) ** 2
    cues = scale_cues(per, th, mask, clarity, upper if enough else mask & (clarity > .4), A, sc, meta, gray.shape)
    rough = scaleguess.guess(cues)
    if p.ppi:
        res, src = float(p.ppi), "estimated from the print and your hints" if p.guess else "entered by you"
    elif meta["dpi_tag"] and 0.3 < spacing_px / meta["dpi_tag"] * 25.4 < 0.7:
        res, src = float(meta["dpi_tag"]), "from the file, and plausible for this print"
    elif cam := traits.camera_ppi(meta, spacing_px):
        res, src = cam, "estimated from the camera's saved distance and lens"
    else:
        res, src = float(rough["ppi"]), "estimated by assuming average adult ridge spacing"
    known = not src.startswith("estimated")
    mm = 25.4 / res / sc                                 # mm per working px
    dist = cv2.distanceTransform(b.astype(np.uint8), cv2.DIST_L2, 5)
    width = float(np.median(2 * dist[sk & mask])) if (sk & mask).any() else 0
    cq = capture_quality(g, e, mask, clarity, gray, A)
    area_mm2 = float(mask.sum()) * mm * mm
    # the likely range of the area when the scale is a guess
    lo, hi = (1, 1) if known else (res / p.guess[1], res / p.guess[0]) if p.guess else (.8, 1.25) if "camera" in src else (res / rough["high"], res / rough["low"])
    area_range = [round(area_mm2 * lo * lo), round(area_mm2 * hi * hi)]
    spacing_mm = spacing_px * 25.4 / res if known else None
    density = 5 * math.sqrt(2) / (float(np.median(per[upper])) * mm) if known and enough else None
    turned = float(angdiff(p.turned - 90 * p.quarter_turns, 0, 360))
    rot = math.radians(turned)

    pores = find_pores(gray, A, b, th, mask, clarity, p.inverted) if sc < .57 else None

    if pores:                                            # sizes in micrometres, from the ridge spacing
        um = spacing_px * 25400 / res
        for k, to in (("size", "size_um"), ("gap", "gap_um")):
            pores[to] = round(pores[k] * um) if pores[k] else None
        pores["sizes_are_estimates"] = not known

    def pt(px, py):
        q = to_orig @ [px, py, 1]
        return round(float(q[0]), 1), round(float(q[1]), 1)

    rows, minu = [], sorted(minu, key=lambda m: (m["y"], m["x"]))
    for i, m in enumerate(sorted(minu, key=lambda m: (m["y"], m["x"])), 1):
        ox, oy = pt(m["x"], m["y"])
        ref = min(cores, key=lambda c: math.hypot(c["x"] - m["x"], c["y"] - m["y"])) if cores else None
        rows.append(dict(
            id=i, type=m["type"], x=ox, y=oy,
            angle_deg=int(round(math.degrees(-(m["a"] + rot)))) % 360, confidence=m["conf"],
            ridge_spacing_px=round(float(per[m["y"], m["x"]]) / sc, 1),
            core_distance_ridges=round(math.hypot(ref["x"] - m["x"], ref["y"] - m["y"]) / P, 1) if ref else None,
            core_ridge_count=ridge_count(b, ref, m) if ref else None,
            nearest_point_ridges=round(min((math.hypot(o["x"] - m["x"], o["y"] - m["y"]) for o in minu if o is not m),
                                           default=0) / P, 1),
            neighbors=neighbour_counts(minu, i - 1, b),
            part_of=next((q["kind"] for q in parts if math.hypot(q["x"] - m["x"], q["y"] - m["y"]) < q["length"] / 2 + .9 * P), None),
            on_crease=on_crease(m), evidence=m["evidence"], view=dict(x=m["x"], y=m["y"], a=round(m["a"], 3))))

    def sp(L):
        return [dict(zip(("x", "y"), pt(p["x"], p["y"])), view=dict(x=round(p["x"]), y=round(p["y"]))) for p in L]

    counts = {k: sum(m["type"] == k for m in rows) for k in ("ending", "bifurcation", "crossover")}
    cd = [dict(core=i + 1, delta=j + 1, ridges=ridge_count(b, c, d), distance_px=round(math.hypot(c["x"] - d["x"], c["y"] - d["y"]) / sc, 1))
          for i, c in enumerate(cores) for j, d in enumerate(deltas)]
    quality = _quality(cq, good, float(clarity[mask].mean()), area_mm2, len(rows))
    sp_ok = mask & (clarity > .4)
    pv = per[sp_ok] if sp_ok.sum() > 100 else per[mask]

    report = dict(
        file=meta,
        warnings=warnings,
        pattern=pattern,
        quality=quality,
        minutiae_summary=dict(total=len(rows), **counts,
                              high_confidence=sum(m["confidence"] >= .85 for m in rows),
                              on_possible_crease=sum(m["on_crease"] for m in rows),
                              density_per_cm2=round(len(rows) / area_mm2 * 100, 1),
                              **{k + "s": sum(q["kind"] == k for q in parts) for k in PART_KINDS}),
        singular_points=dict(cores=sp(cores), deltas=sp(deltas), core_to_delta_ridge_counts=cd,
                             core_to_core_ridges=ridge_count(b, *cores) if len(cores) == 2 else None,
                             core_axis_deg=int(round(math.degrees(math.atan2(cores[0]["y"] - cores[1]["y"], cores[1]["x"] - cores[0]["x"])))) % 180
                             if len(cores) == 2 else None),
        ridges=dict(
            spacing_px=round(spacing_px, 2), spacing_mm=round(spacing_px * 25.4 / res, 3) if known else None,
            spacing_range_px=[round(float(q) / sc, 1) for q in np.percentile(pv, [5, 95])],
            width_px=round(width / sc, 2), width_share_of_spacing=round(width / float(np.median(per[mask])), 2),
            total_length_in_spacings=round(float(sk.sum()) * 1.12 / P),
            density_per_25mm2=round(5 * math.sqrt(2) * float(sk.sum()) * 1.12 * mm / area_mm2, 1) if known else None,
            flow_coherence=round(float(coh[mask].mean()), 2),
            tightest_curve_radius_ridges=round(1 / max(float(np.percentile(curve[mask], 98)), .02), 1),
            directions=_direction_shares(th, mask, rot)),
        creases=dict(count=len(creases), lines=[
            dict(length_ridges=round(q["length"] / P, 1), view=[round(q[k]) for k in ("x1", "y1", "x2", "y2")],
                 **dict(zip(("x1", "y1", "x2", "y2"), pt(q["x1"], q["y1"]) + pt(q["x2"], q["y2"])))) for q in creases]),
        zones=_zones(clarity, mask, rows, g.shape),
        capture=dict(
            ppi=round(res), ppi_source=src, ridge_color="light" if p.inverted else "dark",
            ridge_color_source="detected" if p.polarity == "auto" else "chosen by you",
            tilt_deg=round(turned if turned else p.tilt, 1) if p.elong > 1.18 or turned else None,
            straightened_by_deg=round(turned, 1),
            usable_area_share_of_image=round(float(mask.sum()) / sc ** 2 / (H0 * W0), 3),
            usable_area_mm2=round(area_mm2), usable_area_range_mm2=area_range,
            scale_known=known, scale_cues=cues, scale_guess=None if known else rough, working_scale=round(sc, 3)),
        minutiae=rows,
        structures=[dict(kind=q["kind"], length_ridges=round(q["length"] / P, 1), **dict(zip("xy", pt(q["x"], q["y"]))),
                         view=dict(x=round(q["x"]), y=round(q["y"]))) for q in parts],
        pores=pores,
        traits=dict(sex=traits.sex_hint(density) if enough or not known else dict(
                        status="too_little", text="Too little clear area above the core to count ridges the way the studies do.", sources=[]),
                    age=traits.age_hint(spacing_mm), health=traits.health_notes(pattern["name"])),
        frame=dict(width=W0, height=H0, view_to_image=[[round(float(v), 6) for v in q] for q in to_orig[:2]], turned_deg=round(turned, 3)),
        direction_grid=_direction_grid(th, mask),
        view=dict(width=g.shape[1], height=g.shape[0]),
    )
    images = _layers(g, n, e, b, sk, th, per, clarity, mask, curve)
    k = min(1.0, 1400 / max(gray.shape))                 # the whole picture, for setting the scale on it
    images["source"] = cv2.resize(gray, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else gray
    report["source_scale"] = round(images["source"].shape[1] / gray.shape[1], 5)
    feats = dict(minutiae=[(m["view"]["x"], m["view"]["y"], m["view"]["a"], m["confidence"]) for m in rows if m["confidence"] >= .5],
                 ids=[m["id"] for m in rows if m["confidence"] >= .5],
                 C=np.cos(2 * th), S=np.sin(2 * th), mask=mask)
    # what merge() needs to join this image with others of the same finger
    feats["merge"] = dict(g=g, n=n.astype(np.float32), sd=(sd / np.median(sd[mask])).astype(np.float32), mask=mask,
                          clarity=clarity.astype(np.float32), e=np.clip(e / (np.sqrt(blur(e * e, P * 2)) + .02), -2, 2).astype(np.float32),
                          points=[(m["x"], m["y"], m["a"], m["conf"], m["type"]) for m in minu], scale=sc)
    return Result(report, images, feats, p.guess)


def scale_cues(per, th, mask, clarity, area, A, sc, meta, shape):
    """What the print shows about its own scale, in pixels of the original picture."""
    if area.sum() < 500:
        area = mask
    rows, cols = mask.sum(1), mask.sum(0)
    # does the outline run along an edge of the picture? Then the print is not all there.
    y, x = np.nonzero(mask & (cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0) == 0))
    q, near = np.linalg.inv(A) @ np.stack([x, y, np.ones(len(x))]), 2.6 * P / sc
    H, W = shape
    left, right, top, foot = ((v < near).mean() > .04 for v in (q[0], W - q[0], q[1], H - q[1]))
    if abs(A[0, 0]) < abs(A[0, 1]):                      # the picture lies on its side
        left, right, top, foot = top, foot, left, right
    # spacing by ridge direction: (1/spacing)^2 = a + b cos 2t + c sin 2t, ignoring outliers
    ok = (mask & (clarity > .4))[::6, ::6]
    stretch = None
    if ok.sum() > 80:
        t = th[::6, ::6][ok]
        v = (np.median(per[mask]) / per[::6, ::6][ok]) ** 2
        X, w = np.stack([np.ones_like(t), np.cos(2 * t), np.sin(2 * t)], 1), np.ones(len(t))
        if np.linalg.eigvalsh(np.cov(X[:, 1:].T))[0] > .08:                # needs ridges in several directions
            for _ in range(8):
                k = np.linalg.lstsq(X * np.sqrt(w)[:, None], v * np.sqrt(w), rcond=None)[0]
                e = v - X @ k
                w = 1 / (1 + (e / (3 * np.median(np.abs(e)) + 1e-6)) ** 2)
            stretch = [round(float(k[1] / k[0]), 4), round(float(k[2] / k[0]), 4)]
    return dict(spacing_px=round(float(np.median(per[area])) / sc, 3), width_px=round(float(np.percentile(rows[rows > 0], 90)) / sc, 1),
                height_px=round(float(np.percentile(cols[cols > 0], 95)) / sc, 1), cut=dict(sides=bool(left or right), ends=bool(top or foot)),
                stretch=stretch, camera=bool(meta["exif"].get("Make") or meta.get("focal_35mm")), focal_35mm=meta.get("focal_35mm"), diagonal_px=round(math.hypot(meta["width_px"], meta["height_px"])))


def _direction_grid(th, mask, step=8):
    """Ridge direction in degrees every few pixels, so points added by hand can be aligned."""
    t = np.round(np.degrees(th[step // 2::step, step // 2::step])).astype(int)
    m = mask[step // 2::step, step // 2::step]
    return dict(step=step, rows=[[int(v) if k else -1 for v, k in zip(a, b)] for a, b in zip(t, m)])


def _near_line(x, y, q):
    dx, dy = q["x2"] - q["x1"], q["y2"] - q["y1"]
    t = np.clip(((x - q["x1"]) * dx + (y - q["y1"]) * dy) / (dx * dx + dy * dy + 1e-6), 0, 1)
    return math.hypot(x - q["x1"] - t * dx, y - q["y1"] - t * dy)


def _drop_small(b, area):
    k, lab, st, _ = cv2.connectedComponentsWithStats(b.astype(np.uint8), connectivity=8)
    keep = st[:, cv2.CC_STAT_AREA] >= area
    keep[0] = False
    return keep[lab]


def _quality(cq, good, clarity, area, n):
    checks = []

    def add(name, score, value, words):
        i = 2 if score >= .66 else 1 if score >= .33 else 0
        checks.append(dict(name=name, score=round(score * 100), status=("poor", "fair", "good")[i],
                           value=value, note=words[i]))
    add("Ridge clarity", level(clarity, .2, .75), f"{good:.0%} of the area is clear",
        ("Much of the pattern is unreadable.", "Some regions are unreliable.", "Ridges are easy to follow."))
    add("Contrast", level(cq["contrast"], .06, .45), f"{cq['contrast']:.0%} of full range",
        ("Ridges barely stand out.", "Contrast is low but usable.", "Ridges stand out well."))
    add("Sharpness", level(cq["sharp"], .20, .28), f"edge slope {cq['sharp']:.2f}",
        ("The image is blurred.", "Edges are somewhat soft.", "Ridge edges are crisp."))
    add("Noise", level(cq["noise"], .40, .04), f"{cq['noise']:.0%} of ridge contrast",
        ("Heavy grain or speckle.", "Some grain is visible.", "Little grain."))
    add("Lighting", level(cq["lighting"], .20, .04), f"{cq['lighting']:.0%} variation",
        ("Lighting is very uneven.", "Lighting is somewhat uneven.", "Lighting is even."))
    ink = cq["ink"]
    word = "Thin, broken ridges: a dry finger or light pressure." if ink < .5 else \
           "Thick, merging ridges: a wet finger, heavy ink or pressure."
    add("Ink or moisture", level(abs(ink - .5), .24, .06), f"{ink:.0%} ridge, {1 - ink:.0%} valley",
        (word, word, "Ridges and valleys are balanced."))
    add("Area captured", level(area, 25, 160), f"about {area:.0f} mm²",
        ("Only a small part of the finger.", "A partial print.", "A good share of the fingertip."))
    s = {c["name"]: c["score"] / 100 for c in checks}
    total = (.5 * s["Ridge clarity"] + .2 * s["Area captured"] + .1 * s["Contrast"] + .1 * s["Sharpness"] +
             .05 * s["Noise"] + .05 * s["Ink or moisture"]) * (.4 + .6 * level(n, 4, 20))
    i = round(total * 100)
    return dict(overall=i, rating="good" if i >= 66 else "fair" if i >= 40 else "poor", checks=checks)


def _direction_shares(th, mask, rot):
    """Share of the print running in each of 12 directions (0 = level, 90 = upright)."""
    d = np.degrees(-(th[mask] + rot)) % 180
    h = np.bincount(np.round(d / 15).astype(int) % 12, minlength=12)
    return [round(float(v), 3) for v in h / h.sum()]


def _zones(clarity, mask, rows, shape):
    """Clarity and point count for a 3 by 3 grid."""
    h, w = shape
    out = []
    for i, a in enumerate(("top", "middle", "bottom")):
        for j, b in enumerate(("left", "center", "right")):
            y0, y1, x0, x1 = i * h // 3, (i + 1) * h // 3, j * w // 3, (j + 1) * w // 3
            m = mask[y0:y1, x0:x1]
            out.append(dict(zone=f"{a} {b}", covered=round(float(m.mean()), 2),
                            clear=round(float((clarity[y0:y1, x0:x1][m] > .5).mean()), 2) if m.sum() > 50 else None,
                            points=sum(x0 <= r["view"]["x"] < x1 and y0 <= r["view"]["y"] < y1 for r in rows)))
    return out


def _heat(a, mask, cmap):
    h = cv2.applyColorMap((np.clip(a, 0, 1) * 255).astype(np.uint8), cmap)
    h[~mask] = 255
    return h


def _layers(g, n, e, b, sk, th, per, clarity, mask, curve):
    flat = np.clip(150 - n * 62, 0, 255).astype(np.uint8)
    en = e / (np.sqrt(blur(e * e, P * 2)) + 1e-3)
    en = np.where(mask, np.clip(128 - en * 80, 0, 255), 255).astype(np.uint8)
    lines = np.where(cv2.dilate(sk.astype(np.uint8), np.ones((2, 2), np.uint8)) > 0, 20, 255).astype(np.uint8)
    d = cv2.cvtColor(np.clip(g * .35 + 165, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    for y in range(7, g.shape[0], 14):
        for x in range(7, g.shape[1], 14):
            if mask[y, x]:
                dx, dy = 5.5 * math.cos(th[y, x]), 5.5 * math.sin(th[y, x])
                cv2.line(d, (round((x - dx) * 8), round((y - dy) * 8)), (round((x + dx) * 8), round((y + dy) * 8)),
                         (150, 70, 20), 1, cv2.LINE_AA, 3)
    med = float(np.median(per[mask]))
    return dict(original=g, flattened=flat, enhanced=en, binary=np.where(b, 0, 255).astype(np.uint8),
                skeleton=lines, directions=d,
                clarity=_heat(clarity, mask, cv2.COLORMAP_VIRIDIS),
                spacing=_heat((per / med - .7) / .6, mask, cv2.COLORMAP_VIRIDIS),
                curvature=_heat(curve / .3, mask, cv2.COLORMAP_VIRIDIS))


# --------------------------------------------------------------------------- comparison
RINGS = [(1.5 * P * k, 8 + 4 * k) for k in range(1, 6)]


def _descriptors(f):
    """Ridge directions sampled on rings around each minutia, relative to it."""
    M = np.array(f["minutiae"], np.float32).reshape(-1, 4)
    rel = np.array([(r * math.cos(t), r * math.sin(t)) for r, k in RINGS for t in np.arange(k) * 2 * np.pi / k])
    ca, sa = np.cos(M[:, 2:3]), np.sin(M[:, 2:3])
    x = np.round(M[:, :1] + rel[:, 0] * ca - rel[:, 1] * sa).astype(int)
    y = np.round(M[:, 1:2] + rel[:, 0] * sa + rel[:, 1] * ca).astype(int)
    h, w = f["mask"].shape
    ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    x, y = np.clip(x, 0, w - 1), np.clip(y, 0, h - 1)
    ok &= f["mask"][y, x]
    z = (f["C"][y, x] + 1j * f["S"][y, x]) * np.exp(-2j * M[:, 2:3])
    return M, z.astype(np.complex64) * ok, ok


def compare(fa: dict, fb: dict) -> dict:
    """Align two sets of minutiae and score how well they agree."""
    none = dict(score=0, matched=0, overlap_a=0, overlap_b=0, pairs=[], transform=None)
    if min(len(fa["minutiae"]), len(fb["minutiae"])) < 4:
        return none
    A, za, oa = _descriptors(fa)
    B, zb, ob = _descriptors(fb)
    both = oa.astype(np.float32) @ ob.astype(np.float32).T
    sim = (za @ zb.conj().T).real / np.maximum(both, 1)          # mean cos(2*difference)
    sim = np.where(both >= .3 * za.shape[1], sim, -1)
    order = np.argsort(-sim, axis=None)[:220]
    hB, wB = fb["mask"].shape
    hA, wA = fa["mask"].shape
    best = (-1.0, None)

    def evaluate(rot, t):
        c, s = math.cos(rot), math.sin(rot)
        R = np.array([[c, -s], [s, c]])
        X = A[:, :2] @ R.T + t
        d = np.hypot(X[:, None, 0] - B[None, :, 0], X[:, None, 1] - B[None, :, 1])
        da = np.abs(angdiff(A[:, None, 2] + rot, B[None, :, 2]))
        ok = (d < 1.55 * P) & (da < math.radians(24)) & (sim > .35)
        cost = np.where(ok, d / P + da * 1.5 - sim, 9)
        pairs, ua, ub = [], set(), set()
        for k in np.argsort(cost, axis=None)[:int(ok.sum())]:
            i, j = divmod(int(k), len(B))
            if i not in ua and j not in ub:
                pairs.append((i, j))
                ua.add(i)
                ub.add(j)
        xi, yi = np.round(X[:, 0]).astype(int), np.round(X[:, 1]).astype(int)
        ia = (xi >= 0) & (xi < wB) & (yi >= 0) & (yi < hB)
        ia[ia] = fb["mask"][yi[ia], xi[ia]]
        Y = (B[:, :2] - t) @ R
        xj, yj = np.round(Y[:, 0]).astype(int), np.round(Y[:, 1]).astype(int)
        ib = (xj >= 0) & (xj < wA) & (yj >= 0) & (yj < hA)
        ib[ib] = fa["mask"][yj[ib], xj[ib]]
        na, nb, m = max(int(ia.sum()), len(pairs)), max(int(ib.sum()), len(pairs)), len(pairs)
        if m < 3:
            return 0.0, pairs, na, nb
        q = float(np.mean([sim[p] for p in pairs]))
        # share of features that agree, discounted when only a few could be checked
        return m / math.sqrt((na + 4) * (nb + 4)) * max(q, 0) * min(1, m / 11) ** .5, pairs, na, nb

    done = []
    mid = A[:, :2].mean(0)
    for k in order:
        i, j = divmod(int(k), len(B))
        if sim[i, j] < .45:
            break
        rot = float(angdiff(B[j, 2], A[i, 2]))
        c, s = math.cos(rot), math.sin(rot)
        t = B[j, :2] - np.array([[c, -s], [s, c]]) @ A[i, :2]
        spot = np.array([[c, -s], [s, c]]) @ mid + t
        if any(abs(angdiff(rot, q[0])) < .05 and math.hypot(*(spot - q[1])) < .4 * P for q in done):
            continue                                     # an equivalent alignment was already scored
        done.append((rot, spot))
        r = evaluate(rot, t)
        for _ in range(2):                                     # refit on the matched pairs
            if len(r[1]) < 4:
                break
            pa, pb = A[[p[0] for p in r[1]], :2], B[[p[1] for p in r[1]], :2]
            u, v = pa - pa.mean(0), pb - pb.mean(0)
            rot2 = math.atan2(float((u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum()), float((u * v).sum()))
            c, s = math.cos(rot2), math.sin(rot2)
            t2 = pb.mean(0) - np.array([[c, -s], [s, c]]) @ pa.mean(0)
            r2 = evaluate(rot2, t2)
            if r2[0] <= r[0]:
                break
            r, rot, t = r2, rot2, t2
        if r[0] > best[0]:
            best = (r[0], (rot, t, r))
    if best[1] is None:
        return none
    rot, t, (raw, pairs, na, nb) = best[1]
    return dict(score=round(raw * 100, 1), matched=len(pairs), overlap_a=na, overlap_b=nb,
                pairs=[[fa["ids"][i], fb["ids"][j]] for i, j in pairs],
                transform=dict(rotation_deg=round(math.degrees(rot), 1),
                               shift_ridges=[round(float(q) / P, 1) for q in t]))


def same_finger(score, agreement, overlap):
    """Points and ridges must both support it. Among 2,880 pairs of different fingers the
    sum below never passed 0.72, so 0.85 leaves a margin."""
    return score >= 26 and agreement > .35 and overlap > .15 and score / 100 + agreement > .85


def judge(m, quality_a, quality_b):
    """Turn a comparison into plain words. The limits come from the check in README.md.

    m["agreement"] says how well the ridges themselves coincide once the points are lined up.
    """
    s, r = m["score"], m["agreement"]
    if m["matched"] >= 6 and same_finger(s, r, m["overlap"]):
        return "similar", "The minutiae line up and the ridges between them coincide. These look like the same finger."
    if min(quality_a, quality_b) < 50:
        return "inconclusive", "At least one image is too poor to rule a match in or out."
    if min(m["overlap_a"], m["overlap_b"]) < 8:
        return "inconclusive", "Too little of the two prints overlaps to say anything useful."
    if s >= 40 or r > .33:
        return "inconclusive", "Some points line up, but not enough to tell either way."
    return "different", "Few points line up, or the ridges between them do not coincide. These look like different fingers, or areas that barely overlap."
