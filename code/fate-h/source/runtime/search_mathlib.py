"""BM25 over the exported declarations of the frozen Mathlib environment."""
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from common import ROOT, sha


def tokens(s):
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    return re.findall(r"[a-zA-Z0-9]+|[^\x00-\x7f\s]", s.casefold())


class MathlibSearch:
    def __init__(self, path, lock_file=None):
        self.path = Path(path)
        self.lock = json.loads(Path(lock_file or ROOT / "provenance/mathlib-index.lock.json").read_text())
        self.index_sha256 = sha(self.path)
        if self.index_sha256 != self.lock["sha256"]:
            raise RuntimeError("MATHLIB_INDEX_CHANGED")
        self.docs = [json.loads(x) for x in self.path.open() if x.strip()]
        self.by_name = {d["name"].casefold(): i for i, d in enumerate(self.docs)}
        self.index = defaultdict(list); self.lengths = []
        for i, d in enumerate(self.docs):
            t = tokens(d["name"] + " " + d["type"]); self.lengths.append(len(t))
            for term, count in Counter(t).items(): self.index[term].append((i, count))
        self.avg = sum(self.lengths)/max(1, len(self.lengths))

    def search(self, query, k=10):
        if not isinstance(query, str) or not query.strip() or len(query) > 4000:
            raise ValueError("Nonempty Mathlib query <= 4000 characters required")
        if k != 10: raise ValueError("Frozen top-10 search")
        scores = defaultdict(float); n = len(self.docs)
        for term in set(tokens(query)):
            hits = self.index.get(term, [])
            idf = math.log(1 + (n-len(hits)+.5)/(len(hits)+.5))
            for i, tf in hits:
                scores[i] += idf * tf * 2.5/(tf + 1.5*(.25+.75*self.lengths[i]/self.avg))
        order = sorted(scores, key=lambda i: (-scores[i], self.docs[i]["name"]))[:k]
        exact = self.by_name.get(query.strip().casefold())
        if exact is not None:
            # An exact qualified declaration name is an unambiguous lookup.
            order = [exact] + [i for i in order if i != exact][:k-1]
        return {"query": query, "results": [dict(self.docs[i], score=scores[i]) for i in order],
                "index": "fixed_mathlib_environment", "index_sha256": self.index_sha256,
                "environment": self.lock["environment"], "retrieval": "exact_name_then_BM25",
                "top_k": 10, "network_access": False}
