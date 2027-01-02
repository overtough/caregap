"""CareGap Radar local web application.

Run:
    python app.py
Then open http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

from pipeline.live_score import simulator_config, simulate, score_bundle
from pipeline.tasks import ASSIGNEES, CARE_TEAM, TaskStore


ROOT = Path(__file__).resolve().parent
PROCESSED = ROOT / "data" / "processed"
STATIC = ROOT / "static"
EXAMPLES = ROOT / "examples"

app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
# Open bundles are capped so a huge upload cannot exhaust memory or CPU.
app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024
TASKS = TaskStore(ROOT / "data")


def _read_json(path: Path):
    if not path.exists():
        abort(404)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _actor() -> str:
    value = (request.headers.get("X-CareGap-Actor") or "").strip()
    return value[:60] or "Care team"


def _cohort_patients() -> list:
    path = PROCESSED / "cohort.json"
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f).get("patients", [])


_SEED_STATE = {"checked": False}


def _seed_tasks_if_needed() -> None:
    """Seed a handful of demo outreach tasks the first time the queue is read."""

    if _SEED_STATE["checked"]:
        return
    _SEED_STATE["checked"] = True
    if TASKS.list():
        return
    patients = _cohort_patients()
    if not patients:
        return
    ranked = sorted(patients, key=lambda p: p.get("risk_probability", 0), reverse=True)
    picks = [p for p in ranked if p.get("top_gap")][:5]
    if not picks:
        return
    today = date.today()
    plan = [
        {"status": "open", "priority": "high", "assignee": "Maya Patel, RN", "due": 2},
        {"status": "open", "priority": "medium", "assignee": "Dr. Chen", "due": 5},
        {"status": "in_progress", "priority": "high", "assignee": "Maya Patel, RN", "due": 1},
        {"status": "open", "priority": "low", "assignee": "Unassigned", "due": 10},
        {"status": "done", "priority": "medium", "assignee": "Jordan Lee, Care Manager", "due": -1},
    ]
    for patient, item in zip(picks, plan):
        TASKS.create(
            {
                "title": f"Outreach: {patient['top_gap']}",
                "patient_id": patient["id"],
                "patient_name": patient["name"],
                "priority": item["priority"],
                "status": item["status"],
                "assignee": item["assignee"],
                "due_date": (today + timedelta(days=item["due"])).isoformat(),
                "note": f"{patient['risk_tier']} risk · {patient['care_gap_count']} gap(s) flagged at the snapshot.",
            }
        )


@app.after_request
def _security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def _too_large(_error):
    return jsonify({"error": "Payload too large (3 MB limit)"}), 413


@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


@app.get("/api/health")
def health():
    return jsonify(
        {
            "status": "ok",
            "artifacts": (PROCESSED / "metrics.json").exists(),
            "tasks_file": TASKS.path.exists(),
        }
    )


@app.get("/api/cohort")
def cohort():
    return jsonify(_read_json(PROCESSED / "cohort.json"))


@app.get("/api/metrics")
def metrics():
    return jsonify(_read_json(PROCESSED / "metrics.json"))


@app.get("/api/patients/<patient_id>")
def patient(patient_id: str):
    # Patient IDs are UUIDs; keep the path lookup simple and safe.
    if not patient_id.replace("-", "").isalnum() or len(patient_id) > 64:
        abort(400)
    path = PROCESSED / "patients" / f"{patient_id}.json"
    return jsonify(_read_json(path))


@app.get("/api/config")
def config():
    return jsonify(
        {
            "llm_enabled": bool(os.environ.get("OPENAI_API_KEY") or os.environ.get("CAREGAP_LLM_BASE_URL")),
            "llm_default_model": os.environ.get("CAREGAP_LLM_MODEL", "gpt-4o-mini"),
            "cohort_file": "data/processed/cohort.json",
        }
    )


# ---------- Risk simulator ----------
@app.get("/api/simulator")
def simulator():
    try:
        return jsonify(simulator_config())
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 503


@app.post("/api/simulate")
def simulate_route():
    body = request.get_json(silent=True)
    inputs = body.get("inputs") if isinstance(body, dict) else None
    if not isinstance(inputs, dict):
        return jsonify({"error": "Body must be JSON with an 'inputs' object"}), 400
    try:
        result = simulate(inputs)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify(result)


# ---------- FHIR R4 live intake ----------
@app.get("/api/fhir/sample")
def fhir_sample():
    return jsonify(_read_json(EXAMPLES / "fhir_bundle_sample.json"))


@app.post("/api/fhir/score")
def fhir_score():
    body = request.get_json(silent=True)
    bundle = body.get("bundle") if isinstance(body, dict) else None
    try:
        result = score_bundle(bundle)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 503
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify({"error": str(exc) or "Invalid FHIR bundle"}), 400
    TASKS.audit("fhir.scored", _actor(), {"patients": len(result["patients"]), "tables": result["tables"]})
    return jsonify(result)


# ---------- Outreach tasks + audit trail ----------
@app.get("/api/tasks")
def list_tasks():
    _seed_tasks_if_needed()
    return jsonify(
        {
            "tasks": TASKS.list(),
            "assignees": list(ASSIGNEES),
            "team": list(CARE_TEAM),
        }
    )


@app.post("/api/tasks")
def create_task():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "JSON body required"}), 400
    pid = body.get("patient_id") or None
    patient_name = body.get("patient_name") or ""
    if pid:
        match = next((p for p in _cohort_patients() if p["id"] == pid), None)
        if match is None:
            return jsonify({"error": "Unknown patient_id"}), 400
        patient_name = match["name"]
    try:
        task = TASKS.create(
            {
                "title": body.get("title"),
                "patient_id": pid,
                "patient_name": patient_name,
                "gap_id": body.get("gap_id"),
                "priority": body.get("priority", "medium"),
                "assignee": body.get("assignee") or "Unassigned",
                "due_date": body.get("due_date"),
                "note": body.get("note") or "",
            }
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    TASKS.audit("task.created", _actor(), {"task_id": task["id"], "title": task["title"], "patient_id": pid})
    return jsonify(task), 201


@app.patch("/api/tasks/<task_id>")
def update_task(task_id: str):
    if not task_id.replace("-", "").isalnum() or len(task_id) > 64:
        abort(400)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "JSON body required"}), 400
    patch = {key: body[key] for key in ("title", "priority", "status", "assignee", "due_date", "note") if key in body}
    try:
        task = TASKS.update(task_id, patch)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    if task is None:
        return jsonify({"error": "Task not found"}), 404
    TASKS.audit("task.updated", _actor(), {"task_id": task["id"], "changes": sorted(patch)})
    return jsonify(task)


@app.get("/api/audit")
def audit_trail():
    return jsonify({"events": TASKS.recent_audit(40)})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"CareGap Radar running at http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
