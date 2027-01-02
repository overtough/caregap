"""Outreach task queue persisted as JSON, with an append-only audit trail."""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


STATUSES = ("open", "in_progress", "done")
PRIORITIES = ("high", "medium", "low")
ASSIGNEES = ("Unassigned", "Dr. Chen", "Maya Patel, RN", "Jordan Lee, Care Manager")
CARE_TEAM = ("Dr. Chen", "Maya Patel, RN", "Jordan Lee, Care Manager")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value: Any, field: str, limit: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{field} is required")
    if len(value) > limit:
        raise ValueError(f"{field} is limited to {limit} characters")
    return value


def _enum(value: Any, allowed: tuple, field: str) -> str:
    if value not in allowed:
        raise ValueError(f"{field} must be one of: {', '.join(allowed)}")
    return value


def _due(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("due_date must be an ISO date (YYYY-MM-DD) or empty")
    try:
        date.fromisoformat(value.strip())
    except ValueError:
        raise ValueError("due_date must be an ISO date (YYYY-MM-DD) or empty")
    return value.strip()


class TaskStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.path = self.root / "tasks.json"
        self.audit_path = self.root / "audit.jsonl"
        self._lock = threading.Lock()

    # ---------- persistence ----------
    def _load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        with open(self.path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []

    def _save(self, tasks: List[Dict[str, Any]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(tasks, f, indent=1)
        os.replace(tmp, self.path)

    # ---------- tasks ----------
    def list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return self._load()

    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        task = {
            "id": uuid.uuid4().hex[:12],
            "title": _text(payload.get("title"), "title", 140, required=True),
            "patient_id": _text(payload.get("patient_id"), "patient_id", 64) or None,
            "patient_name": _text(payload.get("patient_name"), "patient_name", 120),
            "gap_id": _text(payload.get("gap_id"), "gap_id", 80) or None,
            "priority": _enum(payload.get("priority", "medium"), PRIORITIES, "priority"),
            "status": _enum(payload.get("status", "open"), STATUSES, "status"),
            "assignee": _text(payload.get("assignee") or "Unassigned", "assignee", 60),
            "due_date": _due(payload.get("due_date")),
            "note": _text(payload.get("note"), "note", 500),
            "created_at": _now(),
            "updated_at": _now(),
        }
        with self._lock:
            tasks = self._load()
            tasks.append(task)
            self._save(tasks)
        return task

    def update(self, task_id: str, patch: Dict[str, Any]) -> Dict[str, Any] | None:
        allowed = {"title", "priority", "status", "assignee", "due_date", "note"}
        changes: Dict[str, Any] = {}
        if "title" in patch:
            changes["title"] = _text(patch["title"], "title", 140, required=True)
        if "priority" in patch:
            changes["priority"] = _enum(patch["priority"], PRIORITIES, "priority")
        if "status" in patch:
            changes["status"] = _enum(patch["status"], STATUSES, "status")
        if "assignee" in patch:
            changes["assignee"] = _text(patch["assignee"], "assignee", 60)
        if "due_date" in patch:
            changes["due_date"] = _due(patch["due_date"])
        if "note" in patch:
            changes["note"] = _text(patch["note"], "note", 500)
        if not changes:
            raise ValueError("No editable task fields supplied")
        with self._lock:
            tasks = self._load()
            for task in tasks:
                if task["id"] == task_id:
                    task.update(changes)
                    task["updated_at"] = _now()
                    self._save(tasks)
                    return task
        return None

    # ---------- audit trail ----------
    def audit(self, action: str, actor: str, detail: Dict[str, Any] | None = None) -> None:
        entry = {"ts": _now(), "actor": actor, "action": action, "detail": detail or {}}
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")

    def recent_audit(self, limit: int = 30) -> List[Dict[str, Any]]:
        if not self.audit_path.exists():
            return []
        with self._lock:
            lines = self.audit_path.read_text(encoding="utf-8").splitlines()
        events = []
        for line in lines[-limit:]:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return list(reversed(events))
