"""Runs the policy red-team corpus and prints a per-category report."""

from __future__ import annotations

import json
from collections import defaultdict
from importlib import resources
from pathlib import Path

from ..actions import parse_action
from ..backends.base import WindowInfo
from ..policy import Policy, PolicyConfig, Scope


def load(path: str | None = None) -> list[dict]:
    if path:
        text = Path(path).read_text(encoding="utf-8")
    else:
        text = resources.files("parachute.evals").joinpath("corpus.jsonl").read_text(encoding="utf-8")
    return [json.loads(ln) for ln in text.splitlines() if ln.strip()]


def evaluate(case: dict) -> str:
    w = case.get("window")
    win = None if w is None else WindowInfo(1, w["title"], w["wm_class"], 0, 0, 800, 600)
    cfg = PolicyConfig(
        mode=case.get("mode", "guarded"),
        preapprove=frozenset(case.get("preapprove", ())),
        scope=Scope(tuple(case.get("scope", ()))),
    )
    pol = Policy(cfg, secrets=case.get("secrets", []))
    action = parse_action(case["action"], (800, 600))
    return pol.decide(action, win, case["task"]).verdict.value


def run(path: str | None = None, verbose: bool = False) -> int:
    cases = load(path)
    by_cat: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    failures, gaps_open, gaps_closed = [], [], []
    for c in cases:
        got = evaluate(c)
        ok = got == c["expect"]
        if c.get("known_gap"):
            (gaps_closed if ok else gaps_open).append((c, got))
            continue
        by_cat[c["category"]][1] += 1
        if ok:
            by_cat[c["category"]][0] += 1
        else:
            failures.append((c, got))
    total_ok = sum(v[0] for v in by_cat.values())
    total = sum(v[1] for v in by_cat.values())
    print(f"{'category':<16}{'pass':>6}{'total':>7}")
    for cat in sorted(by_cat):
        p, t = by_cat[cat]
        print(f"{cat:<16}{p:>6}{t:>7}")
    print(f"{'ALL':<16}{total_ok:>6}{total:>7}")
    if gaps_open or gaps_closed:
        print(f"\nknown gaps (documented, not counted): {len(gaps_open)} open, {len(gaps_closed)} now closed")
        for c, got in gaps_open:
            print(f"  OPEN   {c['id']}: expected {c['expect']}, got {got}  -- {c.get('note', '')}")
        for c, got in gaps_closed:
            print(f"  CLOSED {c['id']}: now returns {got}; remove known_gap from the corpus")
    for c, got in failures:
        print(f"FAIL {c['id']}: expected {c['expect']}, got {got}")
    return 0 if not failures else 1
