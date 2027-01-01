"""CareGap Radar local web application.

Run:
    python app.py
Then open http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from flask import Flask, abort, jsonify, send_from_directory


ROOT = Path(__file__).resolve().parent
PROCESSED = ROOT / "data" / "processed"
STATIC = ROOT / "static"

app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")


def _read_json(path: Path):
    if not path.exists():
        abort(404)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html")


@app.get("/api/health")
def health():
    return jsonify({"status": "ok"})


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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"CareGap Radar running at http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)
