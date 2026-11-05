"""Conservative adaptation of AgentCue reservation accounting.

Only COMMITTED completions and current reservations occupy the valid-session
cap. INVALID frees that slot after terminal reconciliation, retaining all token
charges and history. No request replay or task-denominator reduction is enabled.
"""
import json
from pathlib import Path

SCHEMA = """CREATE TABLE IF NOT EXISTS policy_incidents(
 id TEXT PRIMARY KEY, worker INTEGER, state TEXT, evidence TEXT, evidence_sha256 TEXT,
 decision TEXT, recovery_ticket TEXT, recovery_turn TEXT);
 CREATE TABLE IF NOT EXISTS policy_decisions(id TEXT PRIMARY KEY, payload TEXT);"""
INFLIGHT = {"RESERVED", "DISPATCHING", "RUNNING"}


def counts(records):
    return {
        "effective_sessions": sum(r["state"] == "COMMITTED" for r in records),
        "invalid_sessions": sum(r["state"] == "INVALID" for r in records),
        "finalized_sessions": sum(r["state"] in ("COMMITTED","INVALID") for r in records),
        "charged_sessions": sum(r["state"] not in ("CANCELLED_BEFORE_MODEL", "NOT_STARTED") for r in records),
        "reserved_or_running": sum(r["state"] in INFLIGHT for r in records),
        "technical_failures": sum(r["state"] == "TECHNICAL_FAILED" for r in records),
        "attempt_records": len(records),
        "native_turn_attempts": sum(bool(r.get("native_turn_id")) for r in records),
    }


def occupied(records):
    return sum(r["state"] in INFLIGHT | {"COMMITTED", "TECHNICAL_FAILED"} for r in records)


def require_budget(records, target):
    n = occupied(records)
    if n > target:
        raise RuntimeError("SESSION_RESERVATION_CAP_EXCEEDED")
    return target - n


def require_settled(board):
    with board.connect() as c:
        if c.execute("SELECT 1 FROM policy_incidents").fetchone():
            raise RuntimeError("UNRESOLVED_INCIDENT_NO_REPLAY")


def pending_review(c):
    return bool(c.execute("SELECT 1 FROM policy_incidents").fetchone())


def blocked_worker(c, worker):
    return pending_review(c)


def blocked_task(c, task):
    return pending_review(c)


def quarantined_tasks(c):
    return set()


def reviewed_work(c, work):
    return False


def continuation_allowed(c, tid, work, worker):
    return False


def ticket_allowed(c, ticket, worker):
    return not pending_review(c)


def bind(c, ticket, tid):
    if pending_review(c):
        raise RuntimeError("INCIDENT_REQUIRES_REVIEW")


def completed(board, c, tid):
    return None


def record_tools(record, directory):
    path = Path(directory) / "tools.jsonl"
    if path.exists():
        with path.open() as stream:record["tool_operations"] = sum(1 for _ in stream)
    else:record["tool_operations"] = 0


def consumption(records):
    deltas = [r.get("usage_delta") for r in records]
    complete = all(isinstance(x, dict) for x in deltas)
    keys = sorted({k for d in deltas if isinstance(d, dict) for k in d})
    return {"known_usage": {k: sum(d.get(k, 0) for d in deltas if isinstance(d, dict)) for k in keys},
            "usage_complete": complete, "missing_usage_records": sum(d is None for d in deltas),
            "accounting": counts(records), "reasoning_tokens_are_not_added_twice": True}


def audit(board):
    with board.connect() as c:
        return {"incidents": c.execute("SELECT COUNT(*) FROM policy_incidents").fetchone()[0],
                "automatic_replay": False, "task_denominator_reduction": False}
