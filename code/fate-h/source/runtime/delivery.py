"""FATE work products, independent of tool-call frequency and correctness."""
OPERATIONS = ["retrieve", "derive", "integrate", "verify"]
# Repair and independent review remain different evidence contracts. They are
# one functional node, counted once per work even when both are published.
RESULT_FUNCTION = {"retrieve": "retrieve", "derive": "derive",
                   "integrate": "integrate", "repair": "verify", "review": "verify"}
RULE_VERSION = "fate_h_four_activity_v4_reuse_localproof_assembly_audit"
FIELDS = {
    "retrieve": {"declarations": list, "applicability": str},
    "derive": {"claim": str, "proof_plan": str, "remaining_goals": list},
    "integrate": {"claim": str, "proof_plan": str, "remaining_goals": list, "check_id": str},
    "repair": {"target": str, "diagnosis": str, "change": str},
    "review": {"target": str, "version": int, "checks": list,
               "findings": str, "verdict": str},
}


def classify(results):
    if not isinstance(results, list) or not results:
        raise ValueError("At least one independently reusable result required")
    kinds = []
    for result in results:
        if not isinstance(result, dict):
            raise ValueError("Result must be an object")
        kind = result.get("type")
        if kind not in RESULT_FUNCTION or result.get("standalone") is not True or kind in kinds:
            raise ValueError("One standalone result per work/type")
        evidence = result.get("evidence")
        if not isinstance(evidence, list) or not evidence or any(
                not isinstance(x, str) or not x.strip() for x in evidence):
            raise ValueError("Concrete evidence references required")
        data = result.get("data", {})
        if not isinstance(data, dict):
            raise ValueError("Result data must be an object")
        for key, typ in FIELDS[kind].items():
            if type(data.get(key)) is not typ:
                raise ValueError("Invalid result field " + kind + "/" + key)
            if not data[key] and key != "remaining_goals":
                raise ValueError("Empty result field " + kind + "/" + key)
        if kind == "review" and data["verdict"] not in ("PASS", "FAIL", "UNRESOLVED"):
            raise ValueError("Invalid peer verdict")
        kinds.append(kind)
    return [k for k in OPERATIONS if k in {RESULT_FUNCTION[t] for t in kinds}]
