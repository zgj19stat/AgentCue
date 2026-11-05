"""Numerical tables for the five final, matched replicates."""
import csv
import json
import math
import statistics as st
from pathlib import Path

from scores.recompute import compute

ROOT = Path(__file__).resolve().parent
ARMS = ("pro", "base", "history")
ROUNDS = tuple(f"R{i}" for i in range(1, 6))


def read(name):
    return json.loads((ROOT / name).read_bytes())


def csv_table(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(header)
        writer.writerows([format(v, '.12g') if isinstance(v, float) else v for v in row] for row in rows)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checked_groups(records, round_field="round", arm_field="arm"):
    groups = {(r[round_field], r[arm_field]): r for r in records}
    require(len(records) == len(groups) == 15, "Expected fifteen unique round/arm pairs")
    require(set(groups) == {(r, a) for r in ROUNDS for a in ARMS}, "Wrong round/arm identities")
    return groups


def proof_process(record):
    repaired = record['repaired_tasks']
    reads = record['peer_reads']
    sessions = record['continuation_sessions']
    require(sessions == 192 and reads >= 0, 'Invalid FATE-H process summary')
    require(len(repaired) == len(set(repaired)), 'Duplicate repaired theorem')
    return repaired, reads, sessions


def deepswe_groups(inputs):
    groups = [g for g in inputs["groups"] if g["benchmark"] == "DeepSWE10"]
    for g in groups:
        require(len(g["items"]) == len({i["id"] for i in g["items"]}) == 10, "Expected ten DeepSWE10 tasks")
        require(all(i["state"] in ("scored", "NO_CANDIDATE") for i in g["items"]), "Unexpected DeepSWE10 state")
    return checked_groups(groups)


def deepswe_round(group):
    # Resolved tasks; F2P pass rate averaged over all ten tasks, with a task without a candidate patch counted as zero;
    # number of tasks without a candidate patch.
    rates = []
    for i in group["items"]:
        if i["state"] == "scored":
            passed, total = i["tests"]["f2p"]
            require(0 <= passed <= total and total > 0, "Invalid F2P counts")
            rates.append(passed / total)
        else:
            require(i["reward"] == 0 and i["tests"] is None, "Scored task without a candidate patch")
            rates.append(0.0)
    missing = sum(i["state"] != "scored" for i in group["items"])
    return sum(i["reward"] for i in group["items"]), 100 * sum(rates) / len(rates), missing


def main_tables(output):
    primary, _ = compute(read("scores/score_inputs.json"))
    reviews = checked_groups(read("Figures/data/review_changes.json")["rows"], "replicate", "guideline")
    requests = read("inputs/review_request_totals.json")
    process = checked_groups(read("inputs/fateh_process.json"))
    deepswe = deepswe_groups(read("scores/score_inputs.json"))
    expected = read("reference/numeric_cells.json")
    results = []
    rows = []

    def add(metric, arm, values, numerator="", denominator=""):
        if values is None:
            value, sd, digits = numerator / denominator, None, 1
        else:
            value, sd, digits = st.mean(values), st.stdev(values), 2
        formatted = [f"{value:.{digits}f}"]
        if sd is not None:
            formatted.append(f"{sd:.{digits}f}")
        require(formatted == expected["main"][metric][arm],
                f"Main table mismatch for {metric}/{arm}: {formatted}")
        results.append((metric, arm, formatted[0], formatted[1] if sd is not None else "",
                        numerator, denominator))

    for arm in ARMS:
        values = [[] for _ in range(9)]
        for rid in ROUNDS:
            key = (rid, arm)
            w = reviews[key]["wrong_to_right"]
            l = reviews[key]["right_to_wrong"]
            tasks, num_reads, sessions = proof_process(process[key])
            good_lb = primary["LongBench v2", rid, arm]
            good_fh = primary["FATE-H", rid, arm]
            ds_resolved, ds_f2p, ds_missing = deepswe_round(deepswe[key])
            require(ds_resolved == primary["DeepSWE10", rid, arm], "DeepSWE10 score mismatch")
            for series, x in zip(values, [100 * good_lb / 125, w, l, good_fh, len(tasks), num_reads / sessions,
                                          10 * ds_resolved, ds_f2p, ds_missing]):
                series.append(x)
            rows.append((rid, arm, good_lb, 125, w, l, good_fh, 100, len(tasks),
                         " ".join(tasks), num_reads, sessions, ds_resolved, 10, f"{ds_f2p:.2f}", ds_missing))
        for metric, series in zip(("lb_accuracy", "lb_wrong_to_right", "lb_right_to_wrong",
                                    "fh_certified", "fh_repairs", "fh_reads_per_session",
                                    "ds_resolved", "ds_f2p_pass_rate", "ds_no_candidate"), values):
            add(metric, arm, series)
        add("lb_requests_per_correction", arm, None, requests["review"][arm] + requests["revision"][arm], sum(values[1]))
    order = list(expected["main"])
    results.sort(key=lambda r: (order.index(r[0]), ARMS.index(r[1])))
    csv_table(output / "main_table.csv", ("metric", "arm", "mean_or_pooled", "sample_sd", "pooled_numerator", "pooled_denominator"), results)
    csv_table(output / "round_process.csv", ("round", "arm", "lb_correct", "lb_denominator", "coded_wrong_to_right",
              "coded_right_to_wrong", "fh_certified", "fh_denominator", "repair_count", "repaired_theorems",
              "peer_read_events", "continuation_sessions", "ds_resolved", "ds_denominator",
              "ds_f2p_pass_rate", "ds_no_candidate"), rows)

    # Paired DeepSWE10 comparison of Pro with History only, task by task within each replicate.
    pairs = []
    for rid in ROUNDS:
        pro = {i["id"]: i for i in deepswe[rid, "pro"]["items"]}
        hist = {i["id"]: i for i in deepswe[rid, "history"]["items"]}
        require(set(pro) == set(hist), "DeepSWE10 task sets differ")
        gain = [t for t in pro if pro[t]["reward"] == 1 and hist[t]["reward"] == 0]
        loss = [t for t in pro if pro[t]["reward"] == 0 and hist[t]["reward"] == 1]
        pairs.append((rid, len(gain), sum(hist[t]["state"] != "scored" for t in gain), len(loss)))
    require([sum(r[k] for r in pairs) for k in (1, 2, 3)] == expected["deepswe10_pairs"],
            "DeepSWE10 paired comparison mismatch")
    csv_table(output / "deepswe10_pro_vs_history.csv", ("round", "pro_resolved_history_unresolved",
              "of_which_history_no_candidate", "history_resolved_pro_unresolved"), pairs)

    counts = checked_groups(read("inputs/longbench_participation.json"))
    participation = []
    for arm in ARMS:
        metrics = {}
        for rid in ROUNDS:
            c = counts[rid, arm]
            edges = [v for i, row in enumerate(c["A"]) for v in row[i+1:]]
            measures = {"published": c["total_published"], "continuation_published": c["new_published"],
                        "collaboration_count": sum(edges), "worker_pairs": sum(v > 0 for v in edges)}
            for i, label in enumerate(("extract", "compare", "inference", "review")):
                measures[label] = sum(row[i] for row in c["B"])
            for label, value in measures.items():
                metrics.setdefault(label, []).append(value)
        for key, series in metrics.items():
            stats = [f"{st.mean(series):.1f}", f"{st.stdev(series):.1f}"]
            require(stats == expected["participation"][key][arm], f"Participation mismatch: {key}/{arm}: {stats}")
            participation.append((key, arm, *series, *stats))
    csv_table(output / "longbench_participation.csv", ("metric", "arm", *ROUNDS, "mean", "sample_sd"), participation)

    certification = []
    for record in read("inputs/fateh_certifications.json"):
        flags = record["tasks"]
        require(len(flags) == len({v[0] for v in flags}) == 100, "Incomplete theorem pool")
        require(all(type(v[1]) is bool for v in flags), "Invalid certification")
        solved = sum(v[1] for v in flags)
        rid, arm = record["round"], record["arm"]
        require(solved == expected["fateh"][rid][arm], f"Certification mismatch {rid}/{arm}")
        certification.append((rid, arm, solved, len(flags)))
    require(len(certification) == len({r[:2] for r in certification}) == 20, "Incomplete FATE-H stages")
    csv_table(output / "fateh_per_team.csv", ("round", "arm", "certified", "denominator"), certification)

    case = next(s["model"] for s in read("Figures/data/latent_snapshots.json") if s["checkpoint"] == 96)
    logged = read("Figures/data/summary_selection_case.json")["values"]
    k = case["type_keys"].index("review")
    case_rows = []
    for worker in (29, 30):
        i = case["worker_ids"].index(worker)
        fit = math.exp(case["beta"][i] + case["gamma"][k] + sum(x*y for x,y in zip(case["Z"][i],case["W"][k])))
        actual = next(x["fitted_mean_count"] for x in logged if x["kind"] == "B" and x["worker"] == worker and x["function"] == "MultiDoc/review")
        require(math.isclose(fit, actual, abs_tol=1e-12, rel_tol=0), "Recorded case mismatch")
        case_rows.append((96, worker, fit, actual))
    csv_table(output / "collaborator_case.csv", ("checkpoint", "worker", "recomputed_mean", "logged_mean"), case_rows)
