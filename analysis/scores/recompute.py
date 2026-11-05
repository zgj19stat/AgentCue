"""Recompute the descriptive tables for the five final rounds using Python 3.8+."""
import json
import statistics
from pathlib import Path

ARMS = ("base", "pro", "history")
DENOMINATORS = {"LongBench v2": 125, "FATE-H": 100, "DeepSWE10": 10}
ROUNDS = tuple("R" + str(i) for i in range(1, 6))


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def binary(value):
    require(type(value) is int and value in (0, 1), "Invalid binary score")
    return value


def compute(data):
    groups = {}
    ids = {}
    deep = {arm: [] for arm in ARMS}
    for group in data["groups"]:
        benchmark, rid, arm = (group[key] for key in ("benchmark", "round", "arm"))
        key = (benchmark, rid, arm)
        require(benchmark in DENOMINATORS and rid in ROUNDS and arm in ARMS and key not in groups, str(key))
        items = group["items"]
        task_ids = {row["id"] for row in items}
        require(len(items) == len(task_ids) == DENOMINATORS[benchmark], "Task identity or denominator mismatch")
        require(task_ids == ids.setdefault(benchmark, task_ids), "Mismatched task set")
        if benchmark == "LongBench v2":
            require(all(type(row["submitted"]) is bool and row["expected"] in ("A", "B", "C", "D") for row in items), "Invalid answer key")
            correct = sum(row["submitted"] and row["choice"] == row["expected"] for row in items)
        elif benchmark == "FATE-H":
            require(all(type(row["verified"]) is bool for row in items), "Invalid Lean verification flag")
            correct = sum(row["verified"] for row in items)
        else:
            for row in items:
                require(row["state"] in ("scored", "NO_CANDIDATE"), "Missing official outcome")
                if row["state"] == "NO_CANDIDATE":
                    require(row["reward"] == 0 and row["tests"] is None, "Invalid no-candidate outcome")
                else:
                    for kind in ("f2p", "p2p"):
                        passed, total = row["tests"][kind]
                        require(all(type(x) is int for x in (passed, total)) and 0 <= passed <= total, "Invalid test counts")
            correct = sum(binary(row["reward"]) for row in items)
            deep[arm].extend(items)
        groups[key] = correct
    require(len(groups) == 45, "Expected five rounds of three arms per benchmark")
    return groups, deep


def render(data):
    groups, deep = compute(data)
    labels = {'base': 'AgentCue Base', 'pro': 'AgentCue Pro', 'history': 'History only'}
    lines = ['# Final experimental results', '',
             'Five replicates per condition. Counts use the included final per-task outcomes.', '',
             '| Benchmark | Condition | R1 | R2 | R3 | R4 | R5 | Total | Success rate | Sample SD (pp) |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for benchmark, denom in DENOMINATORS.items():
        for arm in ('pro', 'base', 'history'):
            values = [groups[benchmark, rid, arm] for rid in ROUNDS]
            n = len(values) * denom
            sd = statistics.stdev(100 * v / denom for v in values)
            cells = [benchmark, labels[arm], *map(str, values), f'{sum(values)}/{n}', f'{sum(values)/n:.2%}', f'{sd:.2f}']
            lines.append('| ' + ' | '.join(cells) + ' |')
    lines += ['', '## DeepSWE10 test outcomes', '',
              'Macro rates below average over tasks with test results. Pooled rates divide total passed tests by total tests. Tasks without a candidate remain in the accuracy denominator. A P2P regression means that at least one originally passing test failed.', '',
              '| Condition | Metric | Macro rate | Passed / total tests | Pooled rate | Coverage | No candidate | P2P regressions |',
              '|---|---|---:|---:|---:|---:|---:|---:|']
    for arm in ('pro', 'base', 'history'):
        rows = deep[arm]
        no_candidate = sum(t['state'] == 'NO_CANDIDATE' for t in rows)
        for kind in ('f2p', 'p2p'):
            pairs = [r['tests'][kind] for r in rows if r['tests'] and r['tests'][kind][1] > 0]
            passed = sum(x for x, _ in pairs)
            total = sum(y for _, y in pairs)
            macro = f'{statistics.mean(x/y for x,y in pairs):.2%}' if pairs else 'NA'
            pooled = f'{passed/total:.2%}' if total else 'NA'
            regressions = str(sum(x < y for x,y in pairs)) if kind == 'p2p' else '-'
            lines.append('| ' + ' | '.join([labels[arm], kind.upper(), macro, f'{passed}/{total}', pooled,
                                           f'{len(pairs)}/{len(rows)}', str(no_candidate), regressions]) + ' |')
    lines += ['', '## Recompute', '',
              'Run `python3 -B analysis/scores/recompute.py` from the repository root. LongBench compares answers with the answer key; FATE-H uses saved Lean certification outcomes; DeepSWE10 uses official rewards and test counts.', '']
    return '\n'.join(lines)


if __name__ == "__main__":
    import sys
    data = json.loads(Path(__file__).with_name("score_inputs.json").read_bytes())
    sys.stdout.buffer.write(render(data).encode("utf-8"))
