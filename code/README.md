# Method implementations

Each benchmark's `source/runtime/` contains the shared board, work selection, participation and collaboration counting, checkpoint estimator, and statistical-summary interfaces. `source/prompts/` contains the benchmark instructions. `experiment_settings.json` provides the numerical settings by replicate and condition.

| Benchmark | Tasks | Evaluation |
| --- | --- | --- |
| LongBench v2 | 125 Multi-Doc QA questions and their source documents | Final answer compared with the answer key in `source/evaluation/`. |
| FATE-H | 100 Lean theorem statements | Verification of the submitted proof against the original theorem. |
| DeepSWE10 | 10 software tasks | Official binary rewards and F2P/P2P test counts. |

These are reference components for integrating AgentCue into an agent runner. A model transport and experiment launcher must be supplied separately. The offline analysis has its own entry point in [`analysis/`](../analysis/README.md).

Two larger benchmark assets are distributed as gzip files. Restore and verify them before using the document store or Mathlib search:

```sh
python3 -B prepare_assets.py
```

Run the method-component checks after installing the Python analysis dependencies:

```sh
python3 -B code/check.py
```

FATE-H proof execution additionally requires Linux sandbox support, Lean 4.28.0, and the Mathlib revision recorded in `fate-h/source/provenance/lean_environment.lock.json`. DeepSWE10 execution requires Docker and the task environments under `deepswe10/evaluator/tasks/`. The provided `evaluation.py` reads official evaluator outputs; it does not call a language model to assign scores.
