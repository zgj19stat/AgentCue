"""Fresh, offline kernel verification of submitted original targets.

Scores use the fixed 100-task denominator. Unattempted tasks are zero.
The verifier can inspect any sealed board, but scientific labels additionally
require a separately accepted live run; this preparation has none.
"""
import json
import sqlite3
from pathlib import Path
from common import ROOT, config, digest, sha, write
from lean_tools import LeanChecker, make_source
from guard import require_output_root
from session_axis import terminal_axes


def verify_submission(board_root, row, tasks, checker, output):
    """Validate the publication's immutable binding before fresh recompilation."""
    task = tasks[row["task"]]
    directory = (board_root / row["relative_dir"]).resolve()
    if (board_root / "checks").resolve() not in directory.parents:
        raise RuntimeError("CHECK_PATH_ESCAPES_BOARD")
    receipt_path = directory / "receipt.json"
    if sha(receipt_path) != row["receipt_sha256"]:
        raise RuntimeError("SUBMITTED_RECEIPT_CHANGED")
    old = json.loads(receipt_path.read_text())
    if old != json.loads(row["receipt"]):
        raise RuntimeError("DATABASE_RECEIPT_MISMATCH")
    candidate = json.loads((directory / "candidate.json").read_text())
    request = digest({"task": task["statement_sha256"], "candidate": candidate,
                      "environment": checker.fingerprint})
    if old["request_sha256"] != request or old["statement_sha256"] != task["statement_sha256"]:
        raise RuntimeError("SUBMITTED_CANDIDATE_CHANGED")
    if old["mode"] != "target":
        raise RuntimeError("INTERMEDIATE_LEMMA_CANNOT_SCORE")
    try:
        source, _, _ = make_source(task, candidate)
    except (ValueError, TypeError, KeyError):
        if old["status"] != "INVALID_INPUT": raise RuntimeError("SOURCE_RECONSTRUCTION_MISMATCH")
    else:
        from hashlib import sha256
        if sha(directory / "Candidate.lean") != old["source_sha256"] or (
                sha256(source.encode()).hexdigest() != old["source_sha256"]):
            raise RuntimeError("SUBMITTED_SOURCE_CHANGED")
    # Failed attempts are useful public repair artifacts, not a free extra
    # proof-search opportunity after the session budget. In particular a
    # previously timed-out tactic must not earn an earlier success checkpoint
    # merely because final verification happens on a less busy machine.
    if not (old["valid"] and old["complete"] and old["status"] == "VERIFIED"):
        return dict(old, final_verification="INELIGIBLE_NOT_VERIFIED_WITHIN_BUDGET")
    fresh = checker.check(task, candidate, output)
    if fresh.get("system_error"): raise RuntimeError("FINAL_CHECK_INFRASTRUCTURE_FAILURE")
    if old["status"] == "VERIFIED" and not fresh["valid"]:
        raise RuntimeError("ONLINE_OFFLINE_PROOF_DISAGREEMENT")
    return fresh


def score(board_root, output, *, checker=None, fixture=False, expected_tasks=None):
    board_root, output = Path(board_root).resolve(), require_output_root(output)
    output.mkdir(parents=True, exist_ok=False)
    checker = checker or LeanChecker()
    expected_tasks = expected_tasks or json.loads((ROOT / "public/tasks.json").read_text())
    expected = {t["task_id"]: t for t in expected_tasks}
    if not fixture and len(expected) != 100: raise ValueError("FATE-H denominator must be 100")
    with sqlite3.connect("file:"+str(board_root / "board.sqlite")+"?mode=ro", uri=True) as c:
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA query_only=ON')
        meta = {r["key"]: json.loads(r["value"]) for r in c.execute("SELECT * FROM meta")}
        if not meta["frozen"]: raise RuntimeError("FINAL_SCORE_REQUIRES_SEALED_STAGE")
        if meta["tasks"] != expected: raise RuntimeError("FROZEN_TASK_POOL_MISMATCH")
        if c.execute("SELECT 1 FROM turns WHERE state NOT IN ('COMMITTED','INVALID')").fetchone():
            raise RuntimeError("UNRESOLVED_TURNS_NO_FINAL_SCORE")
        rows = list(c.execute("""SELECT s.*,l.relative_dir,l.receipt,l.receipt_sha256
            FROM submissions s JOIN lean_checks l ON s.check_id=l.id ORDER BY s.event_id"""))
        closures = [json.loads(r["payload"]) for r in c.execute(
            "SELECT payload FROM events WHERE kind='TURN_CLOSED' ORDER BY id")
            if json.loads(r["payload"])["state"] in ("COMMITTED","INVALID")]
        axes, valid_total = terminal_axes(closures)
        closure = {t:x['attempt_index'] for t,x in axes.items()}
        attempts = {r["task"] for r in c.execute("SELECT DISTINCT task FROM work WHERE owner IS NOT NULL")}
        published = {r["task"] for r in c.execute("SELECT DISTINCT task FROM deliveries")}
        online_solved = {r["task"] for r in c.execute("SELECT task FROM solved")}
        publications=[(r['task'],json.loads(r['payload'])['turn_id']) for r in c.execute('SELECT task,payload FROM deliveries')]
        target_checks=[(r['task'],r['turn_id']) for r in c.execute('SELECT task,turn_id,receipt FROM lean_checks')
                       if (lambda x:x.get('mode')=='target' and x.get('status')!='INVALID_INPUT' and not x.get('system_error'))(json.loads(r['receipt']))]
    first = {}; first_valid = {}; results = []; cache = {}
    for row in rows:
        if row["task"] not in expected or row["turn_id"] not in closure:
            raise RuntimeError("INVALID_SUBMISSION_PROVENANCE")
        key = row["check_id"]
        if key not in cache:
            cache[key] = verify_submission(board_root, row, expected, checker, output / "checks" / key)
        result = cache[key]
        passed = result["valid"] and result["complete"] and result["mode"] == "target"
        if passed: first[row["task"]] = min(first.get(row["task"], closure[row["turn_id"]]), closure[row["turn_id"]])
        credit=axes[row['turn_id']]['first_valid_checkpoint']
        if passed and credit is not None:
            first_valid[row['task']]=min(first_valid.get(row['task'],credit),credit)
        results.append({"submission": row["id"], "task": row["task"], "check_id": key,
                        "first_valid_checkpoint":credit,
                        "finalized_session_index": closure[row["turn_id"]], "verified": passed,
                        "status": result["status"]})
    if online_solved != set(first):
        raise RuntimeError("ONLINE_OFFLINE_SOLVED_SET_DISAGREEMENT")
    denominator = len(expected)
    def covered(items,n):
        return len({task for task,turn in items if turn in axes
                    and axes[turn]['first_valid_checkpoint'] is not None
                    and axes[turn]['first_valid_checkpoint']<=n})
    trajectory = [{"valid_completed_sessions": n, "solved": sum(v <= n for v in first_valid.values()),
                   "success_rate": sum(v <= n for v in first_valid.values())/denominator,
                   "publication_coverage":covered(publications,n),"target_check_coverage":covered(target_checks,n),
                   "boundary":"nth_COMMITTED_close"}
                  for n in config()["report_checkpoints"] if n <= valid_total]
    report = {"state": "OFFLINE_VERIFIED", "benchmark": "TOY_FIXTURE" if fixture else "FATE-H",
              "scientific_result": False, "requires_live_run_acceptance_for_scientific_use": True,
              "denominator": denominator, "solved": len(first), "success_rate": len(first)/denominator,
              "per_task": [{"task": t, "verified": t in first, "first_finalized_session": first.get(t),
                            "first_valid_completed_session":first_valid.get(t)}
                           for t in sorted(expected)],
              "coverage": {"claimed_tasks": len(attempts), "published_tasks": len(published),
                           "executed_target_check_tasks":len({t for t,_ in target_checks}),
                           "submitted_tasks": len({r["task"] for r in rows})},
              "trajectory": trajectory, "submissions": results,
              "session_axis":"COMMITTED valid completions; INVALID is outside cap but retained results and resources remain",
              "terminal_outcome":{"valid_completed_sessions":valid_total,"physical_terminal_attempts":len(closures),
                                  "invalid_sessions":len(closures)-valid_total,"solved":len(first)},
              "scoring": "exists submitted complete proof of unchanged original statement; fresh Lean kernel check",
              "peer_verdict_affects_score": False, "environment": checker.fingerprint,
              "board_sha256": sha(board_root / "board.sqlite"), "external_model_requests": 0}
    write(output / "score.json", report)
    return report
