"""Owned Linux namespaces and cgroup services. No host network or home mount."""
import os
import json
from pathlib import Path
import selectors
import signal
import subprocess
import time
import uuid
from common import ROOT

LEAN_THREADS = 2

class SandboxResourceError(RuntimeError):
    pass

def clean_env():
    return {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
            "XDG_RUNTIME_DIR": "/run/user/" + str(os.getuid())}

def base_mounts(tmp_bytes=64 * 1024**2):
    if os.uname().sysname != "Linux":
        raise RuntimeError("LINUX_SANDBOX_REQUIRED")
    return ["/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--die-with-parent", "--new-session",
            "--disable-userns", "--cap-drop", "ALL", "--ro-bind", "/usr", "/usr",
            "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev",
            "--size", str(tmp_bytes), "--tmpfs", "/tmp", "--dir", "/home",
            "--dir", "/etc", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
            "--setenv", "HOME", "/home/worker", "--setenv", "LANG", "C.UTF-8",
            "--setenv", "TMPDIR", "/tmp"]

def service_command(argv, kind, timeout, *, memory="8G", tasks=64, cpu="200%"):
    unit = "fateh-" + kind + "-" + uuid.uuid4().hex + ".service"
    cmd = ["/usr/bin/systemd-run", "--user", "--quiet", "--wait", "--pipe", "--collect",
           "--unit=" + unit, "-p", "MemoryMax=" + memory, "-p", "MemorySwapMax=0",
           "-p", "TasksMax=" + str(tasks), "-p", "CPUQuota=" + cpu,
           "-p", "Nice=10", "-p", "RuntimeMaxSec=" + str(max(1, int(timeout) + 10)),
           "-p", "KillMode=control-group", "-p", "TimeoutStopSec=2"]
    return unit, cmd + argv

def stop_owned(unit, process):
    if not unit.startswith("fateh-") or not unit.endswith(".service"):
        raise RuntimeError("NON_FATE_UNIT_REFUSED")
    subprocess.run(["/usr/bin/systemctl", "--user", "stop", unit], env=clean_env(),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=10)
    status = subprocess.run(["/usr/bin/systemctl", "--user", "show", unit, "-p", "ActiveState", "--value"],
                            env=clean_env(), capture_output=True, text=True, timeout=10)
    if status.stdout.strip() in {"active", "activating", "deactivating", "reloading"}:
        raise RuntimeError("OWNED_SANDBOX_CLEANUP_FAILED:" + unit)
    with (ROOT / "validation/sandbox-cleanup.jsonl").open("a") as log:
        log.write(json.dumps({"unit": unit, "active_state_after_stop": status.stdout.strip(),
                              "launcher_returncode": process.returncode, "time": time.time(),
                              "cleanup_verified": True}) + "\n")

def lean_command(environment, source, command=None, tmp_bytes=64 * 1024**2):
    lean = Path(environment["lean"]).resolve().parents[1]
    mathlib = Path(environment["workspace"]).resolve()
    source = Path(source).resolve(strict=True)
    if (ROOT / "validation").resolve() not in source.parents:
        raise RuntimeError("SANDBOX_SOURCE_OUTSIDE_VALIDATION")
    # Absolute dependency paths preserve Lean's compiled module references.
    cmd = base_mounts(tmp_bytes) + ["--ro-bind", str(lean), str(lean),
          "--ro-bind", str(mathlib), str(mathlib), "--ro-bind", str(source), "/Candidate.lean",
          "--setenv", "LEAN_PATH", environment["lean_path"],
          "--setenv", "LEAN_NUM_THREADS", "2", "--chdir", str(mathlib)]
    return cmd + (command or [environment["lean"], "-j" + str(LEAN_THREADS), "/Candidate.lean"])

def run_limited(argv, timeout, *, kind="lean", memory="8G", tasks=64,
                output_limit=2 * 1024**2):
    unit, cmd = service_command(argv, kind, timeout, memory=memory, tasks=tasks)
    started = time.monotonic()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         env=clean_env(), start_new_session=True)
    data = bytearray()
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(p.stdout, selectors.EVENT_READ)
            while sel.get_map():
                remaining = timeout - (time.monotonic() - started)
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                for key, _ in sel.select(min(.2, remaining)):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        sel.unregister(key.fileobj)
                    elif len(data) + len(chunk) > output_limit:
                        raise SandboxResourceError("SANDBOX_OUTPUT_LIMIT")
                    else:
                        data.extend(chunk)
            p.wait(timeout=max(.001, timeout - (time.monotonic() - started)))
        result = subprocess.CompletedProcess(cmd, p.returncode, data.decode(errors="replace"), "")
        result.sandbox = {"unit": unit, "network": "isolated_namespace",
                          "memory_max": memory, "pids_max": tasks, "cpu_quota": "200%",
                          "output_limit_bytes": output_limit, "tmp_limit_bytes": 64 * 1024**2,
                          "dependencies": "read_only", "child_cleanup": "cgroup"}
        return result
    finally:
        stop_owned(unit, p)
        p.stdout.close()

def check_lean(environment, source, timeout, threads=LEAN_THREADS):
    if threads not in (1, 2):raise ValueError('LEAN_THREAD_BOUND')
    marker = "FATE_SANDBOX_EXEC_READY\n"
    wrapper = "import os,sys;print('FATE_SANDBOX_EXEC_READY',flush=True);os.execv(sys.argv[1],sys.argv[1:])"
    result = run_limited(lean_command(environment, source, ["/usr/bin/python3", "-c", wrapper,
                                                          environment['lean'], '-j' + str(threads), '/Candidate.lean']), timeout)
    if marker not in result.stdout:
        raise OSError("LEAN_SANDBOX_BOOTSTRAP_FAILED:" + result.stdout[-2000:])
    result.stdout = result.stdout.replace(marker, "", 1)
    result.sandbox['lean_threads'] = threads
    result.sandbox['cleanup_verified'] = True  # run_limited returned after stop_owned.
    return result
