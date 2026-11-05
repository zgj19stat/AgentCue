"""FATE-specific persistence layered onto the existing transactional board."""
import json
import secrets
from common import digest, sha
from delivery import classify, RULE_VERSION
import pro_review
import invitations
from tool_validation import evidence_id, check_id as validate_check_id

SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence(
 id TEXT PRIMARY KEY,turn_id TEXT,worker INTEGER,task TEXT,kind TEXT,payload TEXT,event_id INTEGER);
CREATE TABLE IF NOT EXISTS lean_checks(
 id TEXT PRIMARY KEY,turn_id TEXT,worker INTEGER,task TEXT,relative_dir TEXT,receipt TEXT,receipt_sha256 TEXT);
CREATE TABLE IF NOT EXISTS submissions(
 id TEXT PRIMARY KEY,task TEXT,delivery TEXT,check_id TEXT,turn_id TEXT,event_id INTEGER);
CREATE TABLE IF NOT EXISTS solved(
 task TEXT PRIMARY KEY,submission TEXT,check_id TEXT,event_id INTEGER);
CREATE TABLE IF NOT EXISTS lean_quotas(turn_id TEXT PRIMARY KEY,count INTEGER NOT NULL);
"""


class FateStorage:
    def evidence(self, c, eid):
        evidence_id(eid, "evidence_id")
        row = c.execute("SELECT * FROM evidence WHERE id=?", (eid,)).fetchone()
        if not row: raise ValueError("Unknown evidence receipt")
        return dict(row, payload=json.loads(row["payload"]))

    def add_evidence(self, c, tid, task, kind, payload):
        worker = self.turn(c, tid)["worker"]
        eid = "E-" + secrets.token_hex(12)
        event = self.event(c, "SOURCE_READ", {"turn_id": tid, "worker": worker, "task": task,
                                            "kind": kind, "evidence_id": eid})
        c.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?)",
                  (eid, tid, worker, task, kind, json.dumps(payload), event))
        return eid

    def get_check(self, c, check_id):
        validate_check_id(check_id, "check_id")
        row = c.execute("SELECT * FROM lean_checks WHERE id=?", (check_id,)).fetchone()
        if not row: raise ValueError("Unknown Lean check")
        path = self.root / row["relative_dir"] / "receipt.json"
        if not path.is_file() or sha(path) != row["receipt_sha256"]:
            raise RuntimeError("LEAN_RECEIPT_CHANGED")
        return dict(row, receipt=json.loads(row["receipt"]))

    def reserve_check(self, tid):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE"); self.turn(c, tid)
            c.execute("INSERT OR IGNORE INTO lean_quotas VALUES(?,0)", (tid,))
            n = c.execute("SELECT count FROM lean_quotas WHERE turn_id=?", (tid,)).fetchone()[0]
            if n >= self.cfg["max_lean_checks_per_session"]:
                raise ValueError("LEAN_CHECK_BUDGET_EXHAUSTED")
            c.execute("UPDATE lean_quotas SET count=count+1 WHERE turn_id=?", (tid,))
            return n + 1

    def save_check(self, tid, task, check_id, relative_dir, receipt):
        with self.connect() as c:
            worker = self.turn(c, tid)["worker"]
            path = self.root / relative_dir / "receipt.json"
            c.execute("INSERT INTO lean_checks VALUES(?,?,?,?,?,?,?)",
                      (check_id, tid, worker, task, relative_dir, json.dumps(receipt), sha(path)))
            eid = self.add_evidence(c, tid, task, "lean", {"check_id": check_id, "receipt": receipt})
            return eid

    def publish(self, c, tid, worker, p):
        work = self.own_work(c, worker, p["work_id"], p["lease"])
        results = p["results"]; types = classify(results)
        planned=invitations.work_spec(c,work['id']).get('main_function')
        main=p.get('main_function',planned)
        if self.meta(c,'functional_coordination',False):
            if main not in types:raise ValueError('MAIN_FUNCTION_MUST_HAVE_STANDALONE_RESULT: state main_function and explain function_change_reason if the intended output changed')
            if main!=planned and (not isinstance(p.get('function_change_reason'),str) or not p['function_change_reason'].strip()):
                raise ValueError('FUNCTION_CHANGE_REASON_REQUIRED')
        refs = p.get("inputs", [])
        if not isinstance(refs, list) or len({r["id"] for r in refs}) != len(refs):
            raise ValueError("Distinct exact input references required")
        evidence = {x for r in results for x in r["evidence"]}
        inputs = []
        for ref in refs:
            d = self.published(c, ref["id"])
            if ref.get("version") != d["version"] or not ref.get("use"):
                raise ValueError("Exact version and substantive use required")
            if d["id"] not in evidence or not c.execute(
                    "SELECT 1 FROM reads WHERE worker=? AND delivery=? AND version=?",
                    (worker, d["id"], d["version"])).fetchone():
                raise ValueError("Read and cite every exact input")
            inputs.append(d)
        input_ids = {d["id"] for d in inputs}
        attached={}
        for eid in evidence - input_ids:
            e = self.evidence(c, eid)
            if e["worker"] != worker:
                raise ValueError("Evidence receipt must belong to publisher; peer work is an input")
            # A published E-* Lean/read-check receipt is an explicit public
            # reference to that exact artifact, even without data.check_id.
            if e['kind'] in ('lean','check_read') and e['payload'].get('check_id'):
                ck=self.get_check(c,e['payload']['check_id'])
                attached[ck['id']]={'check_id':ck['id'],'task':ck['task'],'worker':ck['worker'],
                    'mode':ck['receipt']['mode'],'valid':ck['receipt']['valid'],
                    'complete':ck['receipt']['complete'],'evidence_id':eid}
        for result in results:
            data = result["data"]
            if "check_id" in data:
                ck = self.get_check(c, data["check_id"])
                if ck["worker"] != worker or ck["task"] != work["task"]:
                    raise ValueError("Check provenance mismatch")
                if result['type']=='integrate' and (ck['receipt']['mode'] not in ('lemma','target') or
                        ck['receipt'].get('status')=='INVALID_INPUT' or ck['receipt'].get('system_error')):
                    raise ValueError('INTEGRATE_REQUIRES_EXECUTED_LEMMA_OR_TARGET_CHECK')
                attached.setdefault(ck['id'],{'check_id':ck['id'],'task':ck['task'],'worker':ck['worker'],
                    'mode':ck['receipt']['mode'],'valid':ck['receipt']['valid'],'complete':ck['receipt']['complete']})
            if result["type"] == "review":
                target = self.published(c, data["target"])
                pc = c.execute("SELECT * FROM precommits WHERE work_id=? AND worker=?",
                               (work["id"], worker)).fetchone()
                if (not pc or pc["target"] != target["id"] or work["target"] != target["id"]
                        or worker in target["lineage"] or target["id"] not in input_ids
                        or data["version"] != target["version"]):
                    raise ValueError("Independent source-first exact-version review required")
                pro_review.validate_finish(self, c, work, worker, data)
        lineage = sorted({worker} | {x for d in inputs for x in d["lineage"]})
        check = None
        if p.get("submit_proof") is not None:
            if not any(r["type"] in ("retrieve", "derive", "integrate", "repair") for r in results):
                raise ValueError("Proof submission requires a substantive retrieve, derive, integrate or repair result")
            if set(p["submit_proof"]) != {"check_id"}: raise ValueError("Submit exact checked artifact only")
            check = self.get_check(c, p["submit_proof"]["check_id"])
            if check["worker"] != worker or check["task"] != work["task"] or check["receipt"]["mode"] != "target":
                raise ValueError("Submission must be this author's checked original target")
            if not any(self.evidence(c, e)["payload"].get("check_id") == check["id"]
                       for e in evidence - input_ids):
                raise ValueError("Submission must cite its exact check receipt")
        did = "D-" + secrets.token_hex(12)
        payload = {"results": results, "inputs": refs, "turn_id": tid, "main_function":main,
                   'attached_checks':sorted(attached.values(),key=lambda x:x['check_id']),
                   "planned_function":planned,"function_change_reason":p.get('function_change_reason')}
        c.execute("INSERT INTO deliveries VALUES(?,?,?,?,1,?,?)",
                  (did, work["id"], worker, work["task"], json.dumps(payload), json.dumps(lineage)))
        c.execute("UPDATE work SET state='DONE',lease=NULL WHERE id=?", (work["id"],))
        invitations.published_work(self,c,tid,work['id'])
        self.event(c, "DELIVERY", {"worker": worker, "work_id": work["id"], "delivery_id": did,
            "task": work["task"], "types": types, "input_authors": sorted({d["worker"] for d in inputs}-{worker}),
            "rule_version": RULE_VERSION, "turn_id": tid,"main_function":main,"planned_function":planned,
            "result_types": [r['type'] for r in results],
            "function_change_reason":p.get('function_change_reason')})
        c.execute("INSERT INTO news(worker,task,kind,text,detail,at) VALUES(?,?,?,?,?,?)",
                  (worker, work["task"], "FACT", ("Publication " + did + " " + ",".join(types))[:100],
                   "Use read_delivery for exact content. Peer PASS is not a Lean certificate.", self.clock()))
        submission = None
        if check:
            submission = "P-" + secrets.token_hex(12)
            event = self.event(c, "PROOF_SUBMITTED", {"task": work["task"], "delivery": did,
                "check_id": check["id"], "submission": submission, "turn_id": tid,
                "verified": check["receipt"]["valid"] and check["receipt"]["complete"]})
            c.execute("INSERT INTO submissions VALUES(?,?,?,?,?,?)",
                      (submission, work["task"], did, check["id"], tid, event))
            if check["receipt"]["valid"] and check["receipt"]["complete"] and not check["receipt"]["system_error"]:
                c.execute("INSERT OR IGNORE INTO solved VALUES(?,?,?,?)", (work["task"], submission, check["id"], event))
            # Last submitted candidate is only a navigation convenience; solved is monotone.
            old = c.execute("SELECT version FROM designated WHERE task=?", (work["task"],)).fetchone()
            c.execute("INSERT OR REPLACE INTO designated VALUES(?,?,?,?,?)",
                      (work["task"], did, old[0]+1 if old else 1, check["receipt"].get("source_sha256"), worker))
            self.event(c, "CANDIDATE_DESIGNATED", {"task": work["task"], "delivery": did})
        return {"id": did, "version": 1, "types": types, "submission": submission,
                'attached_checks':payload['attached_checks'],
                "solved": bool(c.execute("SELECT 1 FROM solved WHERE task=?", (work["task"],)).fetchone()),
                "peer_verdict_affects_score": False}
