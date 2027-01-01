"""Concurrently enrich generated patient JSON with grounded LLM brief rewrites.

Run after `pipeline.build_dataset`:

    CAREGAP_LLM_ENV_FILE=/path/to/project/.env \
    CAREGAP_LLM_MODEL=gpt-4o-mini \
    python -m pipeline.llm_enrich --data-dir data/processed --workers 6

The API key is read at runtime from the env file variable
`CAREGAP_LLM_API_KEY`, `OPENAI_API_KEY`, or `CASESENTRY_LLM_API_KEY`. Nothing
is written into the repository. Patients that already have an LLM rewrite are
skipped unless --force is passed.
"""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, Tuple

from .briefs import filter_and_validate_brief
from .llm_brief import generate_llm_brief, llm_available, llm_config


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    os.replace(tmp, path)


def _is_llm_brief(brief: Dict[str, Any]) -> bool:
    return str(brief.get("generator", "")).startswith("Grounded LLM rewrite")


def _process_one(path: Path, force: bool) -> Tuple[str, bool, str, Dict[str, Any]]:
    patient = json.loads(path.read_text(encoding="utf-8"))
    pid = patient.get("patient", {}).get("id", path.stem)
    if not force and _is_llm_brief(patient.get("brief", {})):
        return pid, False, "skipped", {}
    try:
        llm_brief = generate_llm_brief(
            patient_name=patient["patient"]["name"],
            deterministic_brief=patient["brief"],
            evidence=patient["evidence"],
        )
        llm_brief = filter_and_validate_brief(llm_brief, set(patient["evidence"].keys()))
        grounding = llm_brief.get("grounding", {})
        if grounding.get("statements", 0) < 4 or grounding.get("ungrounded", 1) != 0:
            raise ValueError(f"grounding check failed: {grounding}")
        patient["brief"] = llm_brief
        _write_json(path, patient)
        return pid, True, "ok", llm_brief.get("usage", {})
    except Exception as exc:  # retain deterministic brief on any failure
        return pid, False, f"{type(exc).__name__}: {exc}"[:300], {}


def run(data_dir: Path, workers: int = 6, limit: int = 0, force: bool = False) -> None:
    if not llm_available():
        raise SystemExit(
            "No LLM key configured. Set CAREGAP_LLM_ENV_FILE to a project .env, "
            "or export CAREGAP_LLM_API_KEY / OPENAI_API_KEY."
        )
    config = llm_config() or {}
    patients_dir = data_dir / "patients"
    cohort_path = data_dir / "cohort.json"
    order: Dict[str, float] = {}
    if cohort_path.exists():
        cohort = json.loads(cohort_path.read_text(encoding="utf-8"))
        order = {p["id"]: float(p.get("risk_probability", 0)) for p in cohort.get("patients", [])}
    paths = sorted(
        patients_dir.glob("*.json"),
        key=lambda p: (-order.get(p.stem, -1.0), p.name),
    )
    if limit:
        paths = paths[:limit]
    total = len(paths)
    ok = skipped = failed = 0
    tokens_in = tokens_out = 0
    errors = []
    print(
        f"LLM enrich: model={config.get('model')} files={total} workers={workers} "
        f"force={force}",
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_process_one, path, force): path for path in paths}
        for idx, future in enumerate(as_completed(futures), start=1):
            pid, did, status, usage = future.result()
            if did:
                ok += 1
                tokens_in += int(usage.get("prompt_tokens", 0) or 0)
                tokens_out += int(usage.get("completion_tokens", 0) or 0)
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
                if len(errors) < 8:
                    errors.append((pid, status))
            if idx % 25 == 0 or idx == total:
                print(
                    f"  {idx}/{total}: ok={ok} skipped={skipped} failed={failed} "
                    f"tokens_in={tokens_in} tokens_out={tokens_out}",
                    flush=True,
                )
    print(
        f"Done. ok={ok} skipped={skipped} failed={failed} "
        f"tokens_in={tokens_in} tokens_out={tokens_out}",
        flush=True,
    )
    for pid, err in errors:
        print(f"  failed {pid}: {err}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate grounded LLM brief rewrites")
    parser.add_argument("--data-dir", default="data/processed")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0, help="Only process the first N patients")
    parser.add_argument("--force", action="store_true", help="Rewrite patients that already have an LLM brief")
    args = parser.parse_args()
    run(Path(args.data_dir), workers=args.workers, limit=args.limit, force=args.force)


if __name__ == "__main__":
    main()
