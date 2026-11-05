"""One complete, pinned statistical packet per Base/Pro turn.

The first full return is a budgeted read. Repeated reads return an acknowledgement,
not another parameter packet. A database flag alone is not native-return evidence.
"""
import json
import math
from common import digest


def validate_parameters(p):
    if not isinstance(p, dict) or p.get("dimension") != 2:
        raise ValueError("FULL_SUMMARY_DIMENSION")
    if p.get("worker_ids") != list(range(1, 33)) or p.get("type_keys") != [
            "retrieve", "derive", "integrate", "verify"]:
        raise ValueError("FULL_SUMMARY_FIXED_NODES")
    if not isinstance(p.get("version"), str) or not p["version"]:
        raise ValueError("FULL_SUMMARY_VERSION")
    for key, n, width in (("alpha", 32, None), ("beta", 32, None), ("gamma", 4, None),
                          ("Z", 32, 2), ("W", 4, 2)):
        v = p.get(key)
        if not isinstance(v, list) or len(v) != n:
            raise ValueError("FULL_SUMMARY_SHAPE:" + key)
        values = v
        if width:
            if any(not isinstance(row, list) or len(row) != width for row in v):
                raise ValueError("FULL_SUMMARY_SHAPE:" + key)
            values = [x for row in v for x in row]
        if any(type(x) not in (float, int) or not math.isfinite(x) for x in values):
            raise ValueError("FULL_SUMMARY_FINITE:" + key)
    return p


def require_read(board, c, tid):
    turn = board.turn(c, tid)
    core = json.loads(turn["core"])
    if core is not None and board.meta(c, "summary_read_" + tid) is None:
        raise ValueError("READ_COMPLETE_CORE_BEFORE_CHOICE")


def read_core(board, c, tid):
    turn = board.turn(c, tid)
    core = json.loads(turn["core"])
    if core is None:
        return {"available": False, "version": None, "parameters": None}
    validate_parameters(core)
    packet = {"available": True, "version": core["version"],
              "parameter_sha256": digest(core), "parameters": core}
    old = board.meta(c, "summary_read_" + tid)
    if old is not None:
        if old != packet:
            raise RuntimeError("PINNED_SUMMARY_CHANGED")
        return {"available": True, "version": core["version"],
                "parameter_sha256": packet["parameter_sha256"], "already_returned": True}
    board.put(c, "summary_read_" + tid, packet)
    board.event(c, "FULL_SUMMARY_READ", {"turn_id": tid, "worker": turn["worker"],
                                      "version": core["version"],
                                      "parameter_sha256": packet["parameter_sha256"]})
    return packet
