"""Local Lean proof checks using the pinned environment and Linux sandbox."""
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from common import ROOT, config, digest, write, sha
from linux_sandbox import check_lean, SandboxResourceError

ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
FORBIDDEN = re.compile(
    r"\b(?:sorry|admit|axiom|opaque|unsafe|unsafeCast|native_decide|ofReduceBool|"
    r"import|namespace|end|section|theorem|lemma|def|abbrev|instance|example|"
    r"variable|universe|open|export|inductive|structure|class|constant|"
    r"syntax|macro|elab|run_tac|run_elab|run_meta|initialize|"
    r"set_option|attribute|declare_syntax_cat|implemented_by|extern)\b|#|@\["
)
SLOTS = threading.BoundedSemaphore(config()["lean_concurrency"])


def process_failure(returncode, output):
    """Compiler diagnostics exit 1; runtime crashes must stop the experiment."""
    if returncode not in (0, 1):
        return "LEAN_ABNORMAL_EXIT:" + str(returncode)
    fatal = re.search(r"(?im)^(?:libc\+\+abi: terminating|terminate called |"
                      r"INTERNAL PANIC:|Segmentation fault\b|LLVM ERROR:)", output)
    if fatal:
        return "LEAN_RUNTIME_FAILURE:" + output[fatal.start():].splitlines()[0][:1000]
    return None


def strip_comments(text):
    """Strip nested Lean comments without allowing an unterminated suffix."""
    out = []
    i = depth = 0
    in_string = False
    while i < len(text):
        if depth:
            if text.startswith("/-", i): depth += 1; i += 2
            elif text.startswith("-/", i): depth -= 1; i += 2
            else: out.append("\n" if text[i] == "\n" else " "); i += 1
        elif not in_string and text.startswith("/-", i):
            depth = 1; out.append(" "); i += 2
        elif not in_string and text.startswith("--", i):
            j = text.find("\n", i)
            i = len(text) if j < 0 else j
        else:
            ch = text[i]; out.append(ch)
            if ch == '"' and (i == 0 or text[i-1] != "\\"): in_string = not in_string
            i += 1
    if depth or in_string:
        raise ValueError("Unterminated comment or string")
    return "".join(out)


def validate_term(value, name="proof"):
    if not isinstance(value, str) or not value.strip() or len(value.encode()) > 262144:
        raise ValueError("Invalid " + name + " size")
    clean = strip_comments(value)
    blocked = FORBIDDEN.search(clean)
    if blocked:
        raise ValueError("Unsupported command/placeholder in " + name + ": " + blocked.group(0) +
                         ". Supply a proof term or a closed proposition, not a command or sorry/admit.")
    return value


def make_source(task, candidate):
    if not isinstance(candidate, dict):
        raise ValueError("Candidate must be an object")
    if set(candidate) - {"proof", "helpers", "mode", "lemma_type"}:
        raise ValueError("Only proof, typed helpers, mode and lemma_type are accepted")
    proof = validate_term(candidate.get("proof"))
    mode = candidate.get("mode", "target")
    if mode not in ("target", "lemma"):
        raise ValueError("Unknown check mode")
    helpers = candidate.get("helpers", [])
    if not isinstance(helpers, list) or len(helpers) > 32:
        raise ValueError("At most 32 typed helper proofs")
    seen = set(); helper_text = []
    for h in helpers:
        if not isinstance(h, dict) or set(h) != {"name", "type", "proof"} or not isinstance(h["name"], str) or not re.fullmatch(r"aux_[A-Za-z0-9_]+", h["name"]):
            raise ValueError("Helper needs aux_name, closed type and proof")
        if h["name"] in seen: raise ValueError("Duplicate helper")
        seen.add(h["name"])
        typ = validate_term(h["type"], "helper type")
        # := is legal inside record values, named arguments and let expressions.
        # A parenthesized type keeps it inside Lean's term grammar. The fixed
        # source wrapper, command filter, sandbox and kernel audit still apply.
        helper_text.append("set_option autoImplicit false in\ntheorem " + h["name"] + " : (\n" +
                           "\n".join("  " + line for line in typ.splitlines()) +
                           "\n) :=\n" + validate_term(h["proof"]))
    original = task["formal_statement"]
    if hashlib.sha256(original.encode()).hexdigest() != task["statement_sha256"]:
        raise ValueError("Frozen statement hash mismatch")
    if mode == "target":
        if "lemma_type" in candidate: raise ValueError("Cannot replace the target type")
        # Use a callable replacement to preserve exact Lean backslashes.
        body, count = re.subn(r":=\s*(?:by\s*)?sorry\s*$", lambda _: ":=\n" + proof, original)
        if count != 1: raise ValueError("Exactly one official final proof hole required")
        body = re.sub(r"^import Mathlib\s*\n", "", body, count=1)
        target = task["theorem_name"]
    else:
        typ = validate_term(candidate.get("lemma_type"), "lemma type")
        body = "set_option autoImplicit false in\ntheorem checked_lemma : (\n" + "\n".join("  " + line for line in typ.splitlines()) + "\n) :=\n" + proof
        target = "checked_lemma"
    # Helpers use fully qualified names or local notation already in Mathlib.
    # Every candidate gets a fresh namespace; FATE's unsolved files are not imported.
    source = ("import Mathlib\nnamespace FATECandidate\n" +
              "\n\n".join(helper_text) + "\n\n" + body +
              "\nend FATECandidate\n#print axioms FATECandidate." + target + "\n")
    return source, "FATECandidate." + target, mode


def parse_axioms(output, target):
    name = re.escape(target)
    found = list(re.finditer(r"['`]" + name + r"['`] (?:depends on axioms:\s*\[([^\]]*)\]|does not depend on any axioms)", output, re.S))
    if not found:
        raise ValueError("Missing final kernel axiom audit")
    raw = found[-1].group(1)
    axioms = sorted(x.strip() for x in raw.split(",") if x.strip()) if raw else []
    if set(axioms) - ALLOWED_AXIOMS:
        raise ValueError("Untrusted axioms: " + ", ".join(set(axioms) - ALLOWED_AXIOMS))
    return axioms


class LeanChecker:
    def __init__(self, environment_file=None):
        p = Path(environment_file or ROOT / "validation/lean_environment.json")
        self.environment_file = p
        if not p.is_file(): raise RuntimeError("LEAN_ENVIRONMENT_NOT_PREPARED")
        self.env = json.loads(p.read_text())
        self.lean = Path(self.env["lean"])
        self.workspace = Path(self.env["workspace"])
        if self.env["version"] != config()["lean_version"]:
            raise RuntimeError("LEAN_VERSION_MISMATCH")
        if self.env["mathlib_revision"] != config()["mathlib_revision"]:
            raise RuntimeError("MATHLIB_VERSION_MISMATCH")
        self.fingerprint = self.env["fingerprint"]
        locked = json.loads((ROOT / "provenance/lean_environment.lock.json").read_text())
        if any(self.env.get(k) != v for k, v in locked.items()):
            raise RuntimeError("FROZEN_ENVIRONMENT_IDENTITY_MISMATCH")
        if sha(self.workspace / "lake-manifest.json") != locked["mathlib_manifest_sha256"]:
            raise RuntimeError("MATHLIB_DEPENDENCY_MANIFEST_CHANGED")

    def check(self, task, candidate, output_dir, timeout=None):
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=False)
        request_hash = digest({"task": task["statement_sha256"], "candidate": candidate,
                               "environment": self.fingerprint})
        write(output_dir / "candidate.json", candidate)
        receipt = {"request_sha256": request_hash, "task": task["task_id"],
                   "statement_sha256": task["statement_sha256"],
                   "environment": self.fingerprint, "valid": False, "complete": False,
                   "system_error": None, "mode": candidate.get("mode", "target") if isinstance(candidate, dict) else None,
                   "model_requests": 0, "started_unix": time.time()}
        try:
            source, target, mode = make_source(task, candidate)
        except (ValueError, TypeError, KeyError) as exc:
            receipt.update(status="INVALID_INPUT", diagnostics=str(exc), elapsed_seconds=0, queue_seconds=0)
            write(output_dir / "receipt.json", receipt)
            return receipt
        path = output_dir / "Candidate.lean"; path.write_text(source)
        receipt.update(source_sha256=sha(path), target=target, mode=mode)
        queued = time.monotonic()
        with SLOTS:
            started = time.monotonic()
            receipt['execution_started_unix'] = time.time()
            env = {"PATH": str(self.lean.parent) + ":/usr/bin:/bin", "LANG": "C.UTF-8",
                   "LEAN_PATH": self.env["lean_path"]}
            limit = config()["lean_timeout_seconds"]
            if timeout is not None: limit = min(limit, timeout)
            try:
                result = check_lean(self.env, path, limit)
                output = result.stdout + result.stderr
                attempts = [{'number':1,'exit_code':result.returncode,'sandbox':result.sandbox,
                             'diagnostics':output[-60000:]}]
                # A terminated, cleaned-up Lean process has no external side
                # effects. Only this exact transient thread-allocation crash
                # permits one local retry, within the original execution budget.
                thread_failure = (result.returncode not in (0,1) and
                                  'failed to create thread' in output and
                                  result.sandbox.get('cleanup_verified') is True)
                receipt['attempts'] = attempts
                write(output_dir/'attempt-1.json',attempts[0])
                if thread_failure and config().get('lean_thread_failure_retry',False):
                    remaining = limit-(time.monotonic()-started)-2
                    if remaining>0:
                        time.sleep(2)
                        result = check_lean(self.env,path,remaining,threads=1)
                        output = result.stdout + result.stderr
                        attempts.append({'number':2,'exit_code':result.returncode,'sandbox':result.sandbox,
                                         'diagnostics':output[-60000:],'reason':'CLEANED_THREAD_ALLOCATION_FAILURE'})
                        write(output_dir/'attempt-2.json',attempts[-1])
                        receipt['thread_failure_recovered'] = process_failure(result.returncode,output) is None
                receipt.update(exit_code=result.returncode, status="COMPILE_FAILED",
                               diagnostics=output[-60000:], sandbox=result.sandbox)
                fatal = process_failure(result.returncode, output)
                if fatal:
                    receipt.update(status="INFRASTRUCTURE_ERROR", system_error=fatal)
                elif result.returncode == 0:
                    try:
                        receipt["axioms"] = parse_axioms(output, target)
                        receipt.update(valid=True, complete=True, status="VERIFIED")
                    except ValueError as exc:
                        receipt.update(status="AUDIT_REJECTED", diagnostics=output[-50000:] + "\n" + str(exc))
            except subprocess.TimeoutExpired as exc:
                receipt.update(status="TIMEOUT", diagnostics="Lean execution exceeded " + str(limit) + " seconds")
            except SandboxResourceError as exc:
                receipt.update(status="RESOURCE_LIMIT", diagnostics=str(exc))
            except OSError as exc:
                receipt.update(status="INFRASTRUCTURE_ERROR", system_error=str(exc), diagnostics=str(exc))
            except RuntimeError as exc:
                receipt.update(status="INFRASTRUCTURE_ERROR", system_error=str(exc), diagnostics=str(exc))
            receipt.update(queue_seconds=started-queued, elapsed_seconds=time.monotonic()-started,
                           execution_finished_unix=time.time())
        receipt["finished_unix"] = time.time()
        write(output_dir / "receipt.json", receipt)
        return receipt
