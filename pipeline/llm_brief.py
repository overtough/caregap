"""Grounded LLM brief rewrite with strict numeric/time-window checks.

The deterministic composer creates a citation-complete clinical brief first.
The LLM rewrites each grounded fact one-for-one, never merging or dropping a
fact. A rewrite is accepted only when, against its source fact:

* every numeric value is preserved exactly (no additions, no omissions);
* every time window is preserved exactly (e.g. 24 months stays 24 months);
* negation is preserved; and
* the output shape is complete.

Accepted rewrites keep the original source-record citation group, so every
claim still resolves to the exact evidence rows. Any failure keeps the
deterministic brief for that patient.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import time
from pathlib import Path
from typing import Any, Dict, List
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import certifi


DEFAULT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


SYSTEM_PROMPT = """You are a careful clinical summarization assistant.
Rewrite each supplied grounded fact individually for a busy clinician.
Rules:
1. Rewrite every fact exactly once. Do not merge, split, drop, or reorder facts.
2. Use ONLY information inside that fact. Never add a number, date, medication,
   diagnosis, recommendation, or claim.
3. Preserve every number, unit, date, and time window EXACTLY. If a fact says
   "prior 24 months", the rewrite must still say "prior 24 months".
4. Preserve negation exactly: no/not/without must not be removed or added.
5. Keep each rewrite short and plain. Total output must stay under 190 words.
6. Return valid JSON only, with one rewrite per fact ID:
{"rewrites":[{"fact_id":"F1","text":"..."},{"fact_id":"F2","text":"..."}]}
"""


def _parse_env_file(path: str | None) -> Dict[str, str]:
    if not path:
        return {}
    try:
        text = open(path, "r", encoding="utf-8", errors="ignore").read()
    except OSError:
        return {}
    values: Dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def llm_config() -> Dict[str, str] | None:
    env_path = os.environ.get("CAREGAP_LLM_ENV_FILE")
    if not env_path and DEFAULT_ENV_FILE.exists():
        env_path = str(DEFAULT_ENV_FILE)
    values = _parse_env_file(env_path)

    def pick(*names: str) -> str:
        for name in names:
            value = os.environ.get(name) or values.get(name)
            if value:
                return value
        return ""

    api_key = pick("CAREGAP_LLM_API_KEY", "OPENAI_API_KEY", "CASESENTRY_LLM_API_KEY")
    base_url = pick("CAREGAP_LLM_BASE_URL", "OPENAI_BASE_URL") or "https://api.openai.com/v1"
    model = pick("CAREGAP_LLM_MODEL") or "gpt-4o-mini"
    if not api_key and not os.environ.get("CAREGAP_LLM_BASE_URL"):
        return None
    return {"api_key": api_key, "base_url": base_url.rstrip("/"), "model": model}


def llm_available() -> bool:
    return llm_config() is not None


def _extract_json(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("LLM did not return JSON")
    return json.loads(text[start : end + 1])


def _post_chat(config: Dict[str, str], body: Dict[str, Any]) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if config["api_key"]:
        headers["Authorization"] = f"Bearer {config['api_key']}"
    data = json.dumps(body).encode("utf-8")
    url = f"{config['base_url']}/chat/completions"
    context = ssl.create_default_context(cafile=certifi.where())
    last_error: Exception | None = None
    for attempt in range(4):
        req = Request(url, data=data, headers=headers, method="POST")
        try:
            with urlopen(req, timeout=90, context=context) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            body_text = ""
            try:
                body_text = exc.read().decode("utf-8", errors="ignore")[:300]
            except Exception:
                pass
            last_error = RuntimeError(f"LLM HTTP {exc.code}: {body_text}")
            if exc.code in {408, 409, 429, 500, 502, 503, 504} and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise last_error
        except URLError as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise
    raise last_error or RuntimeError("LLM request failed")


NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
TIME_WINDOW_RE = re.compile(
    r"(\d+)\s*(?:-|\s)?\s*(day|days|month|months|year|years)\b", re.IGNORECASE
)
NEGATION_RE = re.compile(r"\b(no|not|without|none|never|zero)\b", re.IGNORECASE)


def _numbers(text: str) -> set[float]:
    return {float(match) for match in NUMBER_RE.findall(text)}


def _time_windows(text: str) -> set[tuple[int, str]]:
    out = set()
    for number, unit in TIME_WINDOW_RE.findall(text):
        unit = unit.lower()
        if unit.endswith("s"):
            unit = unit[:-1]
        out.add((int(number), unit))
    return out


def _validate_rewrite(source: str, rewrite: str, fid: str) -> None:
    if not rewrite:
        raise ValueError(f"{fid}: empty rewrite")
    if _numbers(rewrite) != _numbers(source):
        raise ValueError(
            f"{fid}: numeric mismatch source={sorted(_numbers(source))} "
            f"rewrite={sorted(_numbers(rewrite))}"
        )
    if _time_windows(rewrite) != _time_windows(source):
        raise ValueError(
            f"{fid}: time-window mismatch source={sorted(_time_windows(source))} "
            f"rewrite={sorted(_time_windows(rewrite))}"
        )
    if bool(NEGATION_RE.search(rewrite)) != bool(NEGATION_RE.search(source)):
        raise ValueError(f"{fid}: negation changed")


def generate_llm_brief(
    *,
    patient_name: str,
    deterministic_brief: Dict[str, Any],
    evidence: Dict[str, Any],
) -> Dict[str, Any]:
    """Return a validated LLM rewrite, or raise so the caller can fall back."""

    config = llm_config()
    if config is None:
        raise RuntimeError("No LLM endpoint configured")

    facts: List[Dict[str, Any]] = []
    fact_map: Dict[str, Dict[str, Any]] = {}
    block_headers: List[str] = []
    for block in deterministic_brief.get("blocks", []):
        heading = str(block.get("heading", ""))
        statements = []
        for statement in block.get("statements", []):
            cites = [key for key in statement.get("citations", []) if key in evidence]
            if not cites:
                continue
            fid = f"F{len(facts) + 1}"
            statement["_fid"] = fid
            fact_map[fid] = {
                "text": statement.get("text", ""),
                "citations": cites,
                "heading": heading,
                "statement": statement,
            }
            facts.append({"id": fid, "heading": heading, "text": statement.get("text", "")})
            statements.append(statement)
        if statements:
            block_headers.append(heading)
    if not facts:
        raise RuntimeError("No grounded facts available for LLM")

    user_prompt = json.dumps(
        {
            "patient": patient_name,
            "grounded_facts": facts,
            "output_requirements": {
                "rewrite_each_fact_once": True,
                "preserve_every_number_exactly": True,
                "preserve_every_time_window_exactly": True,
                "preserve_negation_exactly": True,
                "max_words": 190,
                "json_shape": '{"rewrites":[{"fact_id":"F1","text":"..."}]}',
            },
        },
        ensure_ascii=False,
    )
    base_messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    last_error: Exception | None = None
    for attempt in range(3):
        body = {
            "model": config["model"],
            "temperature": 0,
            "max_tokens": 900,
            "messages": base_messages,
            "response_format": {"type": "json_object"},
        }
        payload = _post_chat(config, body)
        if payload.get("error"):
            raise RuntimeError(str(payload["error"])[:300])
        content = payload["choices"][0]["message"]["content"]
        try:
            parsed = _extract_json(content)
            rewrites = parsed.get("rewrites")
            if not isinstance(rewrites, list):
                raise ValueError("LLM response missing rewrites list")
            by_id: Dict[str, str] = {}
            for item in rewrites:
                if not isinstance(item, dict):
                    raise ValueError("LLM rewrite item is not an object")
                fid = str(item.get("fact_id", ""))
                if fid not in fact_map or fid in by_id:
                    raise ValueError(f"unknown or duplicate fact_id {fid}")
                text_value = str(item.get("text", "")).strip()
                _validate_rewrite(fact_map[fid]["text"], text_value, fid)
                by_id[fid] = text_value
            if set(by_id) != set(fact_map):
                missing = ",".join(sorted(set(fact_map) - set(by_id)))
                raise ValueError(f"LLM did not rewrite every fact; missing {missing}")
            total_words = sum(len(t.split()) for t in by_id.values())
            if total_words > 230:
                raise ValueError(f"LLM brief too long ({total_words} words)")

            # Reassemble in original block order with full source-record citations.
            out_blocks: List[Dict[str, Any]] = []
            for block in deterministic_brief.get("blocks", []):
                heading = str(block.get("heading", ""))
                statements_out = []
                for statement in block.get("statements", []):
                    fid = statement.get("_fid")
                    if not fid:
                        continue
                    statements_out.append(
                        {
                            "text": by_id[fid],
                            "citations": fact_map[fid]["citations"],
                        }
                    )
                if statements_out:
                    out_blocks.append({"heading": heading, "statements": statements_out})
            count = len(facts)
            return {
                "generator": f"Grounded LLM rewrite ({config['model']}) + source-evidence resolver",
                "read_seconds": 30,
                "blocks": out_blocks,
                "grounding": {
                    "statements": count,
                    "cited_statements": count,
                    "ungrounded": 0,
                    "fact_groups": count,
                },
                "usage": payload.get("usage", {}),
            }
        except ValueError as exc:
            last_error = exc
            if attempt < 2:
                base_messages = base_messages + [
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": (
                            f"Your previous JSON was rejected by the validator: {exc}. "
                            "Rewrite all facts again as JSON. Keep every numeric token exactly "
                            "as it appears in the source fact (including counts like '1 more'), "
                            "keep every time window exactly, and keep negation words such as "
                            "'no', 'not', or 'without'. Return JSON only."
                        ),
                    },
                ]
                continue
            raise
    raise last_error or RuntimeError("LLM rewrite failed after retries")
