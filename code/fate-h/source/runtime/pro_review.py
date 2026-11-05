"""Pro-only theorem-first checks. Peer verdicts never certify a full proof."""
import json
from common import digest

SCHEMA = """CREATE TABLE IF NOT EXISTS pro_records(
 kind TEXT, work TEXT, worker INTEGER, payload TEXT, PRIMARY KEY(kind,work,worker));"""


def enabled(b, c):
    return b.meta(c, "arm") == "pro"


def get(c, kind, work, worker):
    row = c.execute("SELECT payload FROM pro_records WHERE kind=? AND work=? AND worker=?",
                    (kind, work, worker)).fetchone()
    return json.loads(row[0]) if row else None


def put(c, kind, work, worker, payload):
    old = get(c, kind, work, worker)
    if old is not None and old != payload:
        raise ValueError("IMMUTABLE_REVIEW_RECORD")
    c.execute("INSERT OR IGNORE INTO pro_records VALUES(?,?,?,?)",
              (kind, work, worker, json.dumps(payload)))


def precommit(b, c, tid, work, worker, p, generic):
    if not enabled(b, c): return None
    if get(c, "plan", work["id"], worker):
        raise ValueError("PRO_PRECOMMIT_MUST_PRECEDE_TARGET")
    for k, lo, hi in (("scope_constraints", 1, 4), ("verification_questions", 1, 3)):
        v = p.get(k)
        if not isinstance(v, list) or not lo <= len(v) <= hi or len(set(v)) != len(v) or any(
                not isinstance(x, str) or not x.strip() for x in v):
            raise ValueError("Invalid " + k)
    if p.get("confidence") not in ("low", "medium", "high"):
        raise ValueError("Confidence is a required uncalibrated annotation")
    refs = p.get("source_receipts", [])
    if not refs: raise ValueError("Theorem-first source receipt required")
    for ref in refs:
        e = b.evidence(c, ref)
        if e["worker"] != worker or e["task"] != work["task"] or e["kind"] != "task":
            raise ValueError("Source receipt must bind this reviewer and theorem")
        if e["turn_id"] != tid: raise ValueError("Reread original theorem in this review turn")
    payload = {k: p[k] for k in ("scope_constraints", "verification_questions", "confidence", "source_receipts")}
    payload.update(target=work["target"], task=work["task"], inherited_exposure=generic["previous_target_exposure"])
    put(c, "precommit", work["id"], worker, payload)
    return payload


def expose(b, c, tid, target):
    if not enabled(b, c): return None
    worker = b.turn(c, tid)["worker"]
    work = c.execute("SELECT * FROM work WHERE owner=? AND state='CLAIMED' AND target=?",
                     (worker, target["id"])).fetchone()
    if not work: return None
    pre = get(c, "precommit", work["id"], worker)
    if not pre: raise ValueError("Pro precommit required before target")
    old = get(c, "plan", work["id"], worker)
    if old: return old
    event = b.event(c, "PRO_TARGET_EXPOSED", {"turn_id": tid, "worker": worker, "target": target["id"]})
    issues = [{"id": "C%d" % i, "question": q} for i, q in enumerate(pre["scope_constraints"])]
    issues += [{"id": "Q%d" % i, "question": q} for i, q in enumerate(pre["verification_questions"])]
    payload = {"target": target["id"], "version": target["version"], "target_sha256": digest(target["payload"]),
               "worker": worker, "task": work["task"], "after_event": event, "issues": issues}
    payload["sha256"] = digest(payload)
    put(c, "plan", work["id"], worker, payload)
    return payload


def record(b, c, tid, p):
    if not enabled(b, c): raise ValueError("PRO_REVIEW_DISABLED")
    worker = b.turn(c, tid)["worker"]
    work = b.own_work(c, worker, p["work_id"], p["lease"])
    plan = get(c, "plan", work["id"], worker)
    if not plan or p.get("plan_sha256") != plan["sha256"]:
        raise ValueError("EXACT_REVIEW_PLAN_REQUIRED")
    checks = p.get("checks")
    if not isinstance(checks, list) or sorted(x.get("issue_id", "") for x in checks) != sorted(x["id"] for x in plan["issues"]):
        raise ValueError("Exactly one check per planned issue")
    for x in checks:
        if x.get("status") not in ("resolved", "unresolved", "contradicted"):
            raise ValueError("Invalid issue status")
        if any(not isinstance(x.get(k), str) or not x[k].strip() for k in ("tested_predicate", "check_performed", "finding")):
            raise ValueError("Concrete checks and findings required")
        refs = x.get("evidence_ids", [])
        if not refs: raise ValueError("Post-target evidence required")
        for ref in refs:
            e = b.evidence(c, ref)
            if e["worker"] != worker or e["task"] != work["task"] or e["event_id"] <= plan["after_event"]:
                raise ValueError("Evidence must bind reviewer, task and post-target order")
    payload = {"plan_sha256": plan["sha256"], "checks": checks,
               "semantic_resolution_verified": False, "full_proof_certification": False}
    payload["sha256"] = digest(payload)
    put(c, "receipt", work["id"], worker, payload)
    return payload


def validate_finish(b, c, work, worker, data):
    if not enabled(b, c): return
    r = get(c, "receipt", work["id"], worker)
    if not r or data.get("confidence_check_sha256") != r["sha256"]:
        raise ValueError("Exact Pro check receipt required")
    states = [x["status"] for x in r["checks"]]
    if data["verdict"] == "PASS" and any(x != "resolved" for x in states):
        raise ValueError("Unresolved issues cannot receive peer PASS")
    if data["verdict"] == "FAIL" and "contradicted" not in states:
        raise ValueError("Peer FAIL needs a demonstrated defect")


def audit(b):
    with b.connect() as c:
        return {"pro_records": c.execute("SELECT COUNT(*) FROM pro_records").fetchone()[0],
                "peer_pass_is_final_score": False, "new_model_judge": False}
