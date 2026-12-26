"""Flask front end for the fingerprint analyzer.

Run:  python app.py      then open http://127.0.0.1:5000

Uploads are never written to disk. Results stay in memory for up to 30 minutes so
that adding one more image does not repeat the work already done.
"""
import base64
import hashlib
import os
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import cv2
from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

import scaleguess
from analyzer import AnalysisError, analyse, compare, judge
from merge import merge, ridge_check

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 120 * 1024 * 1024
MAX_IMAGES = 10
KEEP_SECONDS = 30 * 60

workers = ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 2)))      # analyses single images
runners = ThreadPoolExecutor(2)                                        # runs whole jobs
lock = threading.Lock()
jobs: dict[str, dict] = {}
cache: OrderedDict[str, tuple] = OrderedDict()                         # key -> (time, Result or AnalysisError)


def tidy():
    """Forget old jobs and results. Call with the lock held."""
    old = time.time() - KEEP_SECONDS
    for k in [k for k, j in jobs.items() if j["time"] < old]:
        del jobs[k]
    for k in [k for k, v in cache.items() if v[0] < old]:
        del cache[k]
    while len(cache) > 24:
        cache.popitem(last=False)


def sweep():
    while True:
        time.sleep(60)
        with lock:
            tidy()


threading.Thread(target=sweep, daemon=True).start()


# ---------------------------------------------------------------- requests
def read_files(*fields):
    out = []
    for field in fields:
        for f in request.files.getlist(field):
            if not f or not f.filename:
                continue
            data = f.read()
            if not data:
                raise AnalysisError(f"{os.path.basename(f.filename)[:80]} is empty.")
            out.append((data, os.path.basename(f.filename)[:200]))
    if not out:
        raise AnalysisError("Please choose an image first.")
    if len(out) > MAX_IMAGES:
        raise AnalysisError(f"Please use at most {MAX_IMAGES} images at a time.")
    return out


def read_options():
    polarity = request.form.get("polarity", "auto")
    if polarity not in ("auto", "dark", "light"):
        polarity = "auto"
    ppi = None
    raw = request.form.get("ppi", "").strip()
    if raw:
        try:
            ppi = float(raw)
        except ValueError:
            raise AnalysisError("Resolution must be a number, for example 500.")
        if not 50 <= ppi <= 5000:
            raise AnalysisError("Resolution must be between 50 and 5000 ppi.")
    guess = None
    if ppi and request.form.get("ppi_low"):                  # the resolution is only an estimate, with a likely range
        try:
            low, high = float(request.form["ppi_low"]), float(request.form.get("ppi_high", ""))
        except ValueError:
            raise AnalysisError("The estimated scale could not be read. Guess it again.")
        if not 0 < low <= ppi <= high < 20000:
            raise AnalysisError("The estimated scale could not be read. Guess it again.")
        guess = (low, high)
    return dict(polarity=polarity, straighten=request.form.get("straighten") == "1", ppi=ppi, guess=guess)


def as_uri(img, limit=None):
    if limit and max(img.shape[:2]) > limit:
        k = limit / max(img.shape[:2])
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 4])
    if not ok:
        raise RuntimeError("PNG encoding failed")
    return "data:image/png;base64," + base64.b64encode(buf).decode()


# ---------------------------------------------------------------- work
def analyse_cached(data, name, opts):
    """Analyse one image, or reuse the result if this exact file was just analysed."""
    key = hashlib.blake2b(data + repr(sorted(opts.items())).encode()).hexdigest() + name
    with lock:
        hit = cache.get(key)
        if hit:
            cache.move_to_end(key)
    if hit is None:
        try:
            res = analyse(data, name, **opts)
        except AnalysisError as e:
            res = e
        hit = (time.time(), res)
        with lock:
            cache[key] = hit
            tidy()
    return hit[1]


def analyse_all(files, opts, job):
    """Analyse every image in parallel, reporting progress. Errors are returned, not raised."""
    job["images"] = [dict(name=n, state="waiting") for _, n in files]

    def one(i):
        job["images"][i]["state"] = "working"
        res = analyse_cached(*files[i], opts)
        job["images"][i]["state"] = "failed" if isinstance(res, AnalysisError) else "done"
        return res
    return list(workers.map(one, range(len(files))))


def do_analyze(files, opts, force, job):
    start = time.perf_counter()
    results = analyse_all(files, opts, job)
    good = [i for i, r in enumerate(results) if not isinstance(r, AnalysisError)]
    if not good:
        if len(files) == 1:
            raise results[0]
        raise AnalysisError("None of these images could be analysed. " + str(results[0]))
    if len(good) == 1:
        res = results[good[0]]
        report = dict(res.report, images=[], merged=None)
        if len(files) > 1:
            report["images"] = [dict(index=0, name=files[good[0]][1], state="main", reason="The only readable image.", file=res.report["file"],
                                     pattern=res.report["pattern"]["name"], quality=res.report["quality"]["overall"],
                                     minutiae=res.report["minutiae_summary"]["total"], warnings=[], outline=None)]
    else:
        res = merge([results[i] for i in good], [files[i][1] for i in good],
                    {good.index(i) for i in force if i in good}, workers, lambda t: job.update(step=t))
        report = res.report
    # number images the way the person sent them
    for q in report["images"]:
        q["index"] = good[q["index"]]
        q["thumb"] = as_uri(results[q["index"]].images["original"], 120)
    if report["merged"]:
        report["merged"]["main"] = good[report["merged"]["main"]]
        for m in report["minutiae"]:
            m["seen_in"] = [good[k] for k in m["seen_in"]]
            m["visible_in"] = [good[k] for k in m["visible_in"]]
    for i, r in enumerate(results):
        if isinstance(r, AnalysisError):
            report["images"].append(dict(index=i, name=files[i][1], state="failed", reason=str(r), can_force=False, thumb=None))
    report["images"].sort(key=lambda q: q["index"])
    report["seconds"] = round(time.perf_counter() - start, 1)
    job["step"] = "Preparing the pictures"
    return dict(report=report, layers={k: as_uri(v) for k, v in res.images.items()})


def do_compare(files, opts, force, job):
    results = analyse_all(files, opts, job)
    for r, label in zip(results, ("first", "second")):
        if isinstance(r, AnalysisError):
            raise AnalysisError(f"Problem with the {label} image: {r}")
    a, b = results
    job["step"] = "Comparing the points"
    m = compare(a.features, b.features)
    job["step"] = "Checking the ridges"
    r, share = ridge_check(a.features, b.features, m["pairs"])
    m.update(agreement=round(r, 2), overlap=round(share, 2))
    m["verdict"], m["explanation"] = judge(m, a.report["quality"]["overall"], b.report["quality"]["overall"])
    side = lambda r, name: dict(image=as_uri(r.images["original"]), view=r.report["view"], file=name,
                                pattern=r.report["pattern"]["name"], quality=r.report["quality"]["overall"],
                                warnings=r.report["warnings"],
                                minutiae=[dict(id=q["id"], type=q["type"], **q["view"]) for q in r.report["minutiae"] if q["confidence"] >= .5])
    return dict(result=m, a=side(a, files[0][1]), b=side(b, files[1][1]))


# ---------------------------------------------------------------- routes
@app.get("/")
def index():
    return render_template("index.html", max_images=MAX_IMAGES)


def read_work(kind):
    if kind == "compare":
        files = read_files("image_a", "image_b")
        if len(files) != 2:
            raise AnalysisError("Please choose two images to compare.")
        return do_compare, files, read_options(), set()
    files = read_files("image")
    force = {int(v) for v in request.form.get("force", "").split(",") if v.strip().isdigit()}
    return do_analyze, files, read_options(), force


@app.post("/api/jobs/<any(analyze, compare):kind>")
def start_job(kind):
    fn, *args = read_work(kind)
    job = dict(time=time.time(), state="working", step=None, images=[], result=None, error=None)
    key = uuid.uuid4().hex

    def run():
        try:
            job["result"] = fn(*args, job)
            job["state"] = "done"
        except AnalysisError as e:
            job.update(state="failed", error=str(e))
        except Exception:
            app.logger.exception("Analysis failed")
            job.update(state="failed", error="Something went wrong while analysing. The terminal running the app has the details.")
    with lock:
        tidy()
        jobs[key] = job
    runners.submit(run)
    return jsonify(job=key), 202


@app.get("/api/jobs/<key>")
def job_status(key):
    with lock:
        job = jobs.get(key)
        if job and job["state"] != "working":
            del jobs[key]                                # results are handed over once
    if not job:
        return jsonify(error="This analysis is no longer available. Please run it again."), 404
    return jsonify({k: job[k] for k in ("state", "step", "images", "result", "error")})


@app.post("/api/<any(analyze, compare):kind>")
def run_now(kind):
    """The same work in one request, handy for scripts."""
    fn, *args = read_work(kind)
    return jsonify(fn(*args, {}))


@app.post("/api/guess-scale")
def api_guess_scale():
    """Estimate the resolution from what an analysis measured, plus optional hints."""
    q = request.get_json(silent=True)
    try:
        c, hints = q["cues"], q.get("hints") or {}
        num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1e6 else 1 / 0
        cues = {k: num(c[k]) for k in ("spacing_px", "width_px", "height_px", "diagonal_px")}
        cues["cut"] = {k: bool(c["cut"][k]) for k in ("sides", "ends")}
        cues["camera"], cues["focal_35mm"] = bool(c.get("camera")), num(c["focal_35mm"]) if c.get("focal_35mm") else None
        cues["stretch"] = [max(-1.0, min(1.0, float(v))) for v in c["stretch"]][:2] if c.get("stretch") else None
        return jsonify(scaleguess.guess(cues, {k: str(v) for k, v in hints.items()}))
    except (TypeError, KeyError, ValueError, IndexError, AttributeError, ZeroDivisionError):
        return jsonify(error="The measurements could not be read. Analyze the image again."), 400


@app.post("/api/forget")
def forget():
    with lock:
        cache.clear()
    return jsonify(ok=True)


@app.errorhandler(AnalysisError)
def on_analysis_error(e):
    return jsonify(error=str(e)), 422


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="These files are over 120 MB together. Please use smaller or fewer images."), 413


@app.errorhandler(Exception)
def server_error(e):
    if isinstance(e, HTTPException):
        return jsonify(error=e.description), e.code
    app.logger.exception("Request failed")
    return jsonify(error="Something went wrong while analysing this image. The terminal running the app has the details."), 500


@app.after_request
def headers(r):
    r.headers["Cache-Control"] = "no-store"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; frame-ancestors 'none'"
    return r


if __name__ == "__main__":
    # 127.0.0.1 keeps the app private to this computer
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False, threaded=True)
