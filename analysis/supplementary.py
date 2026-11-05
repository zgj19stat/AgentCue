"""Supplementary statistics from final session, optimizer, and figure inputs."""
from collections import defaultdict
from statistics import mean, stdev

from tables import ARMS, ROUNDS, csv_table, read, require


def run(output):
    expected = read("reference/numeric_cells.json")
    sessions = read("inputs/longbench_session_costs.json")
    costs = []
    diagnostics = []
    effort = []
    fits = read("inputs/longbench_fit_diagnostics.json")
    req = read("inputs/review_request_totals.json")
    reviews = read("Figures/data/review_changes.json")["rows"]
    for arm in ("common", "base", "pro", "history"):
        groups = [sessions[f"{rid}/{arm}"] for rid in ROUNDS]
        times = [(max(x[2] for x in g["turns"]) - min(x[1] for x in g["turns"])) / 60 for g in groups]
        turns = [x for g in groups for x in g["turns"]]
        require(all(len(g["turns"]) == (64 if arm=="common" else 192) for g in groups), "Bad session denominator")
        # id, started, ended, charged actions, journal intents, input, cached, output
        totals = [sum(t[i] for t in turns) for i in range(3, 8)]
        tokens = [f"{v/1e6:.2f}" for v in totals[2:]]
        minutes = [f"{mean(times):.1f}", f"{stdev(times):.1f}"]
        require([len(turns), totals[0], *tokens, *minutes] == expected["resources"][arm],
                f"Resource table mismatch for {arm}")
        costs.append([arm, len(turns), *totals, *tokens, *minutes])
        fs = [record for record in fits if record[1] == arm]
        starts = [z for f in fs for z in f[5]]
        iters = [z["iterations"] for z in starts]
        elapsed = sum(f[4]-f[3] for f in fs)
        gradient = max(z["projected_gradient_inf"] for z in starts)
        cells = [len(fs), len(starts), min(iters), max(iters), f"{gradient:.2e}", f"{elapsed:.3f}"]
        require(cells == expected["diagnostics"][arm], f"Fit diagnostics mismatch for {arm}: {cells}")
        diagnostics.append([arm, *cells])
        if arm != "common":
            done = sum(g["completed_reviews"] for g in groups)
            require(done == expected["completed_reviews"][arm], "Completed review count mismatch")
            denom = sum(z["wrong_to_right"] for z in reviews if z["guideline"]==arm)
            effort.append((arm, done, req["review"][arm], req["revision"][arm], denom,
                           (req["review"][arm]+req["revision"][arm])/denom))
    csv_table(output/"longbench_resources.csv", ("arm","sessions","charged_board_actions","all_journal_intents",
              "input","cached_input","output","input_M","cached_input_M","output_M","mean_minutes","sample_sd_minutes"), costs)
    csv_table(output/"longbench_fit_diagnostics.csv", ("arm","estimates","starts","min_iterations","max_iterations",
              "max_projected_gradient","elapsed_seconds"), diagnostics)
    csv_table(output/"longbench_review_effort.csv", ("arm","completed_reviews","pooled_review_requests",
              "pooled_revision_requests","coded_wrong_to_right","requests_per_correction"), effort)

    # Render the numerical content of the two empirical progress plots as well.
    curve = read("Figures/data/curves.json")
    domains = read("Figures/data/domains.json")
    fh = read("Figures/data/fateh_progress.json")
    buckets = defaultdict(dict)
    for x in curve:
        buckets["LongBench","checkpoint",str(x["checkpoint"]),x["arm"]][x["run"]]=100*x["correct"]/125
    for x in domains:
        buckets["LongBench","domain",x["domain"],x["arm"]][x["run"]]=100*x["correct"]/x["n"]
    tasks = fh["per_task_certification"]
    for arm in ARMS:
        for i,rid in enumerate(ROUNDS):
            items = [t for t in tasks if t["replicate"]==rid and t["guideline"]==arm]
            require(len(items)==len({t["task"] for t in items})==100,"Incomplete FATE-H curve inputs")
            for j,k in enumerate(fh["checkpoints"]):
                count = sum(t["verified"] and t["first_valid_completed_session"]<=k for t in items)
                require(count==fh["solved_by_arm"][arm][i][j], "FATE-H checkpoint mismatch")
                buckets["FATE-H","checkpoint",str(k),arm][i+1]=count
            for group in fh["subject_groups"]:
                chosen=[t for t in items if t["task"] in group["task_ids"]]
                require(len(chosen)==group["n"],"Subject size mismatch")
                label=group["major"]+" / "+group["subject"]
                buckets["FATE-H","subject",label,arm][i+1]=100*sum(t["verified"] for t in chosen)/len(chosen)
    rows=[]
    for key, data in sorted(buckets.items()):
        require(set(data)==set(range(1,6)),f"Missing matched replicate: {key}")
        vals=[data[i] for i in range(1,6)]
        rows.append((*key,*vals,mean(vals),stdev(vals)))
    csv_table(output/"figure_statistics.csv",("benchmark","panel","group_or_checkpoint","arm",*ROUNDS,
              "mean_percent","sample_sd_pp"),rows)
