"""
Flask Application Server — Redfin Scraper UI (Selenium backend)
"""

import threading
import time
import json
import uuid

from flask import Flask, render_template, request, jsonify
from flask_cors import CORS
from scraper import scrape, search_location, quit_driver

app = Flask(__name__)
CORS(app)

# ─── Job Queue ────────────────────────────────────────────────────────────────
# Selenium must run in a single thread. We queue scrape jobs and process
# them one at a time using a background worker thread.

_jobs: dict = {}          # job_id → {status, result, error, started_at}
_queue: list = []         # list of (job_id, kwargs)
_queue_lock = threading.Lock()
_queue_event = threading.Event()


def _worker():
    """Background thread: pops jobs from the queue and runs the scraper."""
    while True:
        _queue_event.wait()
        _queue_event.clear()
        while True:
            with _queue_lock:
                if not _queue:
                    break
                job_id, kwargs = _queue.pop(0)

            _jobs[job_id]["status"] = "running"
            try:
                listings = scrape(**kwargs)
                _jobs[job_id]["status"] = "done"
                _jobs[job_id]["result"] = listings
            except Exception as e:
                _jobs[job_id]["status"] = "error"
                _jobs[job_id]["error"]  = str(e)


_worker_thread = threading.Thread(target=_worker, daemon=True)
_worker_thread.start()


# ─── Routes ──────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/autocomplete")
def autocomplete():
    """Return location suggestions (uses requests — fast, only text data)."""
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify([])
    try:
        suggestions = search_location(q)
        return jsonify(suggestions[:8])
    except Exception as e:
        return jsonify([])


@app.route("/api/scrape", methods=["POST"])
def start_scrape():
    """
    Submit a scrape job. Returns a job_id immediately.
    The frontend polls /api/status/<job_id> to check for completion.
    """
    body = request.get_json(force=True, silent=True) or {}

    location = body.get("location", "").strip()
    if not location:
        return jsonify({"error": "location is required"}), 400

    kwargs = {
        "location":       location,
        "status":         body.get("status", "for_sale"),
        "min_price":      _int(body.get("min_price")),
        "max_price":      _int(body.get("max_price")),
        "min_beds":       _int(body.get("min_beds")),
        "max_beds":       _int(body.get("max_beds")),
        "min_baths":      _float(body.get("min_baths")),
        "max_baths":      _float(body.get("max_baths")),
        "min_sqft":       _int(body.get("min_sqft")),
        "max_sqft":       _int(body.get("max_sqft")),
        "property_types": body.get("property_types") or None,
        "sort_order":     body.get("sort_order", "recommended"),
        "max_pages":      min(int(body.get("max_pages", 1)), 5),
        "headless":       True,
    }

    job_id = str(uuid.uuid4())[:8]
    _jobs[job_id] = {
        "status":     "queued",
        "result":     None,
        "error":      None,
        "started_at": time.time(),
        "location":   location,
    }

    with _queue_lock:
        _queue.append((job_id, kwargs))
    _queue_event.set()

    return jsonify({"job_id": job_id, "status": "queued"})


@app.route("/api/status/<job_id>")
def job_status(job_id: str):
    """Poll for job completion."""
    job = _jobs.get(job_id)
    if not job:
        return jsonify({"error": "Unknown job"}), 404

    resp = {"status": job["status"], "job_id": job_id}

    if job["status"] == "done":
        listings = job["result"] or []
        resp["count"]    = len(listings)
        resp["listings"] = listings

    elif job["status"] == "error":
        resp["error"] = job.get("error", "Unknown error")

    elif job["status"] == "queued":
        # Tell frontend how many jobs are ahead in the queue
        with _queue_lock:
            position = next((i for i, (jid, _) in enumerate(_queue) if jid == job_id), 0)
        resp["queue_position"] = position

    return jsonify(resp)


@app.route("/api/cleanup", methods=["POST"])
def cleanup():
    """Quit the Selenium browser (called when user is done)."""
    try:
        quit_driver()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── Helpers ─────────────────────────────────────────────────────────────────

def _int(v) -> int | None:
    try:
        return int(v) if v not in (None, "", "null") else None
    except (ValueError, TypeError):
        return None


def _float(v) -> float | None:
    try:
        return float(v) if v not in (None, "", "null") else None
    except (ValueError, TypeError):
        return None


# ─── Entry Point ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("\n🏠  Redfin Scraper UI → http://127.0.0.1:5000\n")
    try:
        app.run(debug=False, port=5000, threaded=True)
    finally:
        quit_driver()
