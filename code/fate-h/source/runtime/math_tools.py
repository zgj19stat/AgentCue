"""Bind declaration search and Lean checking to one frozen Mathlib environment."""
from common import ROOT
from lean_tools import LeanChecker
from search_mathlib import MathlibSearch


class MathTools:
    def __init__(self):
        self.checker = LeanChecker()
        self.search = MathlibSearch(ROOT / ".local/mathlib-index.jsonl")
        if self.search.lock["environment"] != self.checker.fingerprint:
            raise RuntimeError("SEARCH_CHECK_ENVIRONMENT_MISMATCH")
