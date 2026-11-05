"""Resource use of the five final DeepSWE10 replicates, using stage-owned attempts."""
from collections import Counter
from statistics import mean, stdev

from tables import ROUNDS, csv_table, read, require


STAGES = ("common", "base", "pro", "history")
TOKENS = {
    "inputTokens": "observed_input_tokens",
    "cachedInputTokens": "observed_cached_input_tokens",
    "cacheWriteInputTokens": "observed_cache_write_input_tokens",
    "outputTokens": "observed_output_tokens",
    "reasoningOutputTokens": "observed_reasoning_output_tokens",
    "totalTokens": "observed_total_tokens",
}


def resource_totals(stages, fields):
    states = Counter()
    tokens = Counter()
    missing = 0
    stage_seconds = 0.0
    session_seconds = 0.0
    peak = 0
    for stage in stages:
        events = []
        for values in stage["attempts"]:
            require(len(fields) == len(values), "Unexpected attempt fields")
            attempt = dict(zip(fields, values))
            start, end = attempt["start_epoch"], attempt["end_epoch"]
            require(end > start, "Invalid session interval")
            events.extend(((start, 1), (end, -1)))
            session_seconds += end - start
            states[attempt["state"]] += 1
            missing += attempt["totalTokens"] is None
            for key, column in TOKENS.items():
                if attempt[key] is not None:
                    tokens[column] += attempt[key]
        events.sort()
        stage_seconds += events[-1][0] - events[0][0]
        active = 0
        for _, change in events:
            active += change
            peak = max(peak, active)
    attempts = sum(states.values())
    require(set(states) <= {"COMMITTED", "TECHNICAL_FAILED", "POLICY_FAILED"}, "Unexpected session state")
    return {
        "attempts": attempts, "valid_sessions": states["COMMITTED"],
        "technical_failures": states["TECHNICAL_FAILED"], "policy_failures": states["POLICY_FAILED"],
        "attempts_missing_token_usage": missing,
        **{column: tokens[column] for column in TOKENS.values()},
        "complete_total_tokens": None if missing else tokens["observed_total_tokens"],
        "sum_stage_hours": round(stage_seconds / 3600, 6),
        "sum_session_hours": round(session_seconds / 3600, 6),
        "time_weighted_concurrency": round(session_seconds / stage_seconds, 6),
        "peak_within_stage_concurrency": peak,
        "observed_board_requests": sum(s["board_requests_observed"] for s in stages),
        "logged_tool_calls": sum(s["tool_calls_logged"] for s in stages),
    }


def run(output):
    data = read("inputs/deepswe10_session_usage.json")
    fields, stages = data["attempt_fields"], data["stages"]
    keyed = {(s["round"], s["stage"]): s for s in stages}
    require(len(stages) == len(keyed) == 20 and set(keyed) == {(r, a) for r in ROUNDS for a in STAGES},
            "Expected five rounds of Common and three continuations")
    records = []
    for rid in ROUNDS:
        warmup = resource_totals([keyed[rid, "common"]], fields)["valid_sessions"]
        require(warmup == 64, "Incomplete shared warm-up")
        for name in STAGES:
            stage = keyed[rid, name]
            usage = resource_totals([stage], fields)
            count = usage["valid_sessions"]
            cap = 64 if name == "common" else 96
            reason = stage["stop_reason"]
            if reason == "TURN_CAP":
                require(count == cap, "Session cap disagrees with completion receipt")
            else:
                require(reason == "QUIESCENT_NO_ACTIONABLE_WORK" and count < cap
                        and stage["ready_tickets_at_stop"] == 0, "Invalid early-stop record")
            records.append({
                "round": rid, "stage": name, "stage_valid_session_cap": cap,
                "valid_sessions_including_common": count if name == "common" else warmup + count,
                "stop_reason": reason, "ready_tickets_at_stop": stage["ready_tickets_at_stop"], **usage,
            })
    minutes = {}
    for s in stages:
        starts = (r[fields.index("start_epoch")] for r in s["attempts"])
        ends = (r[fields.index("end_epoch")] for r in s["attempts"])
        minutes[s["round"], s["stage"]] = (max(ends) - min(starts)) / 60
    for row in records:
        row["stage_elapsed_minutes"] = round(minutes[row["round"], row["stage"]], 6)
    csv_table(output / "deepswe10_resources.csv", records[0].keys(), [r.values() for r in records])
    summary = []
    for name in (*STAGES, "all"):
        selected = stages if name == "all" else [s for s in stages if s["stage"] == name]
        elapsed = [v for (_, stage), v in minutes.items() if stage == name]
        summary.append({"stage": name, **resource_totals(selected, fields),
                        "mean_stage_minutes": round(mean(elapsed), 6) if elapsed else None,
                        "sample_sd_stage_minutes": round(stdev(elapsed), 6) if elapsed else None})
    csv_table(output / "deepswe10_resources_summary.csv", summary[0].keys(), [r.values() for r in summary])
