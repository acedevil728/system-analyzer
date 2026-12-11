"""BM25 검색 (한글은 문자 2-gram, 영문/숫자는 단어 단위)."""
from __future__ import annotations

import math
import re
from collections import Counter

_WORD = re.compile(r"[A-Za-z0-9_]+|[가-힣]+")


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for w in _WORD.findall(text or ""):
        if re.match(r"[가-힣]", w):
            if len(w) == 1:
                out.append(w)
            else:
                out += [w[i:i + 2] for i in range(len(w) - 1)]
        else:
            w = w.lower()
            out.append(w)
            if "_" in w:  # TB_ORDER_HIST → tb, order, hist 도 색인
                out += [p for p in w.split("_") if len(p) > 1]
    return out


class Bm25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(d) for d in docs]
        self.lens = [len(d) for d in docs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for d, ln in zip(self.docs, self.lens):
            s = 0.0
            for t in set(query):
                tf = d.get(t, 0)
                if not tf:
                    continue
                s += self.idf.get(t, 0) * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * ln / (self.avg or 1)))
            out.append(s)
        return out
