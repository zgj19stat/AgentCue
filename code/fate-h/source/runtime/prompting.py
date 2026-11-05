"""Condition-specific instruction composition; shared capabilities are identical."""
import json
from common import ROOT


def instruction(arm, worker):
    names = {"common": "Common.txt", "base": "Base.txt", "pro": "Pro.txt", "history": "History.txt"}
    if arm not in names or type(worker) is not int or not 1 <= worker <= 32:
        raise ValueError("Fixed condition and worker identity required")
    files = [names[arm], "Shared.txt", "Tools.md"]
    return "You are persistent worker W%02d in the FATE-H team.\n\n" % worker + "\n\n".join(
        (ROOT / "prompts" / f).read_text() for f in files)


def developer(*args):
    return (ROOT / "prompts/Developer.txt").read_text()


def turn_message(tid, context, mode):
    return json.dumps({"session": tid, "mode": mode, "context": context}, ensure_ascii=False)


def validate_final(value):
    if not isinstance(value, dict) or set(value) != {"status", "method_note"}:
        raise ValueError("Final response needs exactly status and method_note")
    if value["status"] not in ("continue", "no_work", "blocked", "completed"):
        raise ValueError("Invalid continuation status")
    if not isinstance(value["method_note"], str) or not value["method_note"].strip() or len(value["method_note"]) > 8000:
        raise ValueError("Bounded private method note required")
    return value
