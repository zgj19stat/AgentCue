"""Refit the seven LongBench R1 Pro snapshots from the frozen count matrices."""
import math
import sys
from pathlib import Path

import numpy as np

from tables import csv_table, read, require

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "refit"))
from checkpoint_estimator import fit_counts, FIXED_WORKER_IDS, FIXED_TYPE_KEYS


def run_refit(output):
    data = read("inputs/longbench_refit_counts.json")
    reference = {s["checkpoint"]: s["model"] for s in read("Figures/data/latent_snapshots.json")}
    require([s["checkpoint"] for s in data["points"]] == list(range(64, 257, 32)), "Missing checkpoints")
    previous = None
    results = []
    for point in data["points"]:
        k = point["checkpoint"]
        cfg = data["config"]
        fitted = fit_counts(point["A"], point["B"], FIXED_WORKER_IDS, FIXED_TYPE_KEYS, k,
                            previous=previous, max_iter=cfg["pgd_iterations"],
                            gradient_tolerance=cfg["gradient_tolerance"],
                            first_checkpoint=cfg["first_summary_checkpoint"])
        previous = fitted
        saved = reference[k]
        for key in ("theta_A", "theta_B"):
            a, b = np.asarray(fitted[key]), np.asarray(saved[key])
            require(a.shape == b.shape, f"{k}/{key}: incompatible dimensions")
            delta = float(np.max(np.abs(a-b)))
            require(math.isfinite(delta) and delta <= 0.02, f"{k}/{key} maximum difference {delta:g} exceeds 0.02")
            results.append((k, key, delta, 0.02, saved["selected_start"], fitted["selected_start"]))
    csv_table(output / "refit_checks.csv", ("checkpoint", "parameter", "max_absolute_difference", "absolute_tolerance",
              "saved_start_index", "refitted_start_index"), results)
