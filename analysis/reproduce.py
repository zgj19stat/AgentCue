"""Offline recomputation. Run from any directory with --output set to a new directory."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from tables import main_tables, require


def check_inputs():
    spec = ROOT / "SHA256SUMS.txt"
    for line in spec.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = ROOT / relative
        require(path.resolve().is_relative_to(ROOT) and path.is_file(), f"Missing input {relative}")
        require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, f"SHA-256 mismatch: {relative}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output directory, created upon successful validation.")
    parser.add_argument("--mode", choices=["all", "tables"], default="all", help="Use tables for the standard-library-only calculations.")
    args = parser.parse_args()
    target = args.output.resolve()
    if target.exists():
        parser.error("Choose a new output directory; existing results are preserved.")
    check_inputs()
    target.parent.mkdir(parents=True, exist_ok=True)
    # Stage outputs beside the destination, so a failed check cannot publish partial results.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".agentcue-build-") as tmp:
        out = Path(tmp) / "outputs"
        out.mkdir()
        result = subprocess.check_output([sys.executable, "-I", "-B", str(ROOT / "scores/recompute.py")])
        require(result == (ROOT / "scores/RESULTS.md").read_bytes(), "Official score report mismatch")
        (out / "scores.md").write_bytes(result)
        main_tables(out)
        from supplementary import run as extra_tables
        extra_tables(out)
        from deepswe_resources import run as deepswe_resources
        deepswe_resources(out)
        if args.mode == "all":
            for key in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
                os.environ[key] = "1"
            from refit_check import run_refit
            from draw_figures import render_and_check
            run_refit(out)
            render_and_check(out)
        require(not target.exists(), "Destination appeared while the validation was running")
        out.rename(target)
    print(f"Verified outputs: {target}")


if __name__ == "__main__":
    main()
