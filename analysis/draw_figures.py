"""Regenerate the manuscript figure files and compare with the references at 144 dpi."""
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image

from tables import csv_table, require

ROOT = Path(__file__).resolve().parent
TIKZ = ("Motivation", "agentcue_framework")
PYTHON = ("toy_loop", "answer_progress", "latent_timeline", "fateh_progress", "published_work", "review_changes")


def render_and_check(output):
    figure_dir = output / "figures"
    figure_dir.mkdir()
    for program in ("pdflatex", "pdftoppm"):
        if not shutil.which(program):
            raise RuntimeError(f"Missing {program}. See the README for installation requirements.")
    with tempfile.TemporaryDirectory(prefix="figure-build-") as scratch:
        work = Path(scratch) / "Figures"
        shutil.copytree(ROOT / "Figures", work)
        require(not list(work.glob("*.pdf")), "Plot source directory must not contain reference PDFs")
        env = {**os.environ, "MPLCONFIGDIR": str(Path(scratch) / "mpl"), "MPLBACKEND": "Agg", "PYTHONDONTWRITEBYTECODE": "1"}
        checks = []
        for name in TIKZ + PYTHON:
            if name in TIKZ:
                command = ["pdflatex", "-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", name + ".tex"]
            else:
                command = [sys.executable, "-B", name + ".py"]
            process = subprocess.run(command, cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if process.returncode:
                raise RuntimeError(f"Figure {name} failed:\n" + process.stdout.decode(errors="replace")[-3000:])
            generated = work / (name + ".pdf")
            a = raster(ROOT / "reference/figures" / generated.name)
            b = raster(generated)
            require(a.shape == b.shape, f"{name}: raster dimensions differ ({a.shape} vs {b.shape})")
            diff = np.abs(a.astype(np.int16) - b.astype(np.int16))
            changed = int(np.any(diff != 0, axis=2).sum())
            maximum = int(diff.max())
            require(maximum <= 1, f"{name}: maximum RGB-channel difference {maximum} exceeds 1/255; check the plotting environment")
            shutil.copyfile(generated, figure_dir / generated.name)
            checks.append((name, 144, a.shape[1], a.shape[0], changed, maximum))
    csv_table(output / "figure_checks.csv", ("figure", "dpi", "width", "height", "changed_pixels", "max_rgb_level_difference"), checks)


def raster(pdf):
    data = subprocess.check_output(["pdftoppm", "-r", "144", "-singlefile", str(pdf)])
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGB"))
