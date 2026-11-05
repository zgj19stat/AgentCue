# Reproducing the results

Run commands from the repository root with a new output directory:

```sh
python3 -B analysis/reproduce.py --mode tables --output ../agentcue-tables
python3 -B analysis/cases/validate.py
```

The table calculation uses the Python standard library. It recomputes results for five replicates and three conditions from the included per-task outcomes and numerical summaries.

For all eight figures and seven independent estimator checks:

```sh
python3 -m pip install -r analysis/requirements.txt
python3 -B analysis/reproduce.py --output ../agentcue-full-output
```

The full mode also requires pdfLaTeX with standalone, TikZ, and lmodern, plus Poppler's `pdftoppm`. The reference environment uses Python 3.10.20, NumPy 1.26.4, SciPy 1.15.3, Matplotlib 3.10.3, and Pillow 11.2.1. CSV floating-point output uses 12 significant digits; table outputs have been checked to match byte-for-byte under Python 3.10.20 and 3.12.14. Figure checks compare equal-sized images at 144 dpi, with a maximum RGB-channel difference of 1/255. Independent refits compare fitted mean matrices with an absolute tolerance of 0.02.

## Inputs and metrics

| Input | Use |
| --- | --- |
| `scores/score_inputs.json` | Per-task LongBench answer outcomes, FATE-H certification flags, and DeepSWE10 rewards and test counts. |
| `Figures/data/` | Numerical inputs for the manuscript figures. |
| `inputs/` | Participation counts, resource measurements, process summaries, and estimator count matrices. |
| `cases/` | Numerical checks for the fitted comparisons in Figures 4(c) and 6(c). |

Counts and task denominators are checked exactly. Error bars use the sample standard deviation across five replicates. LongBench accuracy uses all 125 questions; an unsubmitted answer is incorrect. FATE-H certification refers to the original theorem. DeepSWE10 accuracy uses all ten tasks in each replicate, including tasks without a candidate patch.

The main table's DeepSWE10 F2P rate first averages over ten tasks, assigning zero to tasks without a candidate. The separate score report also gives test coverage and averages restricted to tasks with test results. Resource summaries count the shared warm-up once per replicate and retain missing-usage indicators. Cached input tokens are a subset of input tokens.

Review-adoption counts and repaired-theorem counts are supplied as derived summaries. The scripts recompute their aggregate statistics. Figure cases are descriptive examples; the included numerical checks validate their fitted comparisons rather than adjudicating the underlying reasoning.

Input checksums are in `SHA256SUMS.txt`; successful runs write verified tables and figures to the requested output directory. Analysis does not launch new agent experiments, Lean checks, or container evaluations.
