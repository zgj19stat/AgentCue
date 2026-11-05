# Final experimental results

Five replicates per condition. Counts use the included final per-task outcomes.

| Benchmark | Condition | R1 | R2 | R3 | R4 | R5 | Total | Success rate | Sample SD (pp) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| LongBench v2 | AgentCue Pro | 74 | 76 | 74 | 74 | 74 | 372/625 | 59.52% | 0.72 |
| LongBench v2 | AgentCue Base | 71 | 69 | 74 | 71 | 74 | 359/625 | 57.44% | 1.73 |
| LongBench v2 | History only | 71 | 71 | 72 | 72 | 71 | 357/625 | 57.12% | 0.44 |
| FATE-H | AgentCue Pro | 81 | 80 | 83 | 83 | 80 | 407/500 | 81.40% | 1.52 |
| FATE-H | AgentCue Base | 78 | 81 | 75 | 80 | 79 | 393/500 | 78.60% | 2.30 |
| FATE-H | History only | 79 | 76 | 76 | 79 | 81 | 391/500 | 78.20% | 2.17 |
| DeepSWE10 | AgentCue Pro | 6 | 7 | 8 | 8 | 6 | 35/50 | 70.00% | 10.00 |
| DeepSWE10 | AgentCue Base | 6 | 7 | 8 | 8 | 6 | 35/50 | 70.00% | 10.00 |
| DeepSWE10 | History only | 3 | 6 | 7 | 7 | 5 | 28/50 | 56.00% | 16.73 |

## DeepSWE10 test outcomes

Macro rates below average over tasks with test results. Pooled rates divide total passed tests by total tests. Tasks without a candidate remain in the accuracy denominator. A P2P regression means that at least one originally passing test failed.

| Condition | Metric | Macro rate | Passed / total tests | Pooled rate | Coverage | No candidate | P2P regressions |
|---|---|---:|---:|---:|---:|---:|---:|
| AgentCue Pro | F2P | 91.08% | 1265/1304 | 97.01% | 48/50 | 2 | - |
| AgentCue Pro | P2P | 99.66% | 23370/23527 | 99.33% | 48/50 | 2 | 2 |
| AgentCue Base | F2P | 90.18% | 1207/1256 | 96.10% | 47/50 | 3 | - |
| AgentCue Base | P2P | 100.00% | 22478/22478 | 100.00% | 47/50 | 3 | 0 |
| History only | F2P | 87.20% | 1003/1061 | 94.53% | 42/50 | 8 | - |
| History only | P2P | 97.58% | 17358/17366 | 99.95% | 42/50 | 8 | 2 |

## Recompute

Run `python3 -B analysis/scores/recompute.py` from the repository root. LongBench compares answers with the answer key; FATE-H uses saved Lean certification outcomes; DeepSWE10 uses official rewards and test counts.
