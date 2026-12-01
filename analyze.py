#!/usr/bin/env python3
"""Summarise a results file produced by mcp_run.py. Prints every number used in REPORT.md.

Usage: python3 analyze.py results/mcp_load.jsonl

Latency   = one askAgent call, sent -> answer returned.
Error     = a turn that did not return a usable answer (HTTP/RPC/tool error, timeout, empty answer).
Submitted = conversation that returned "REQUEST SUBMITTED: SC-xxxxxx" and whose reference
            was later found by a lookup from a fresh session.
"""
import json, sys, statistics
from collections import Counter, defaultdict


def pct(xs, p):
    """Percentile with linear interpolation."""
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * p / 100
    f = int(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def load(path):
    rows = [json.loads(l) for l in open(path) if l.strip()]
    run_id = [r for r in rows if r["kind"] == "meta"][-1]["run_id"]  # last run in the file
    rows = [r for r in rows if r.get("run_id") == run_id]
    by = defaultdict(list)
    for r in rows:
        by[r["kind"]].append(r)
    return by["meta"][0], by["turn"], by["conversation"], by["verify"]


def main(path):
    meta, turns, convs, verify = load(path)
    ok = [t for t in turns if t["status"] == "ok"]
    lat = [t["t_end"] for t in ok]
    n = len(lat)

    print(f"Run {meta['run_id']}: concurrency {meta['concurrency']} x {meta['reps']} wave(s), "
          f"{len(convs)} conversations, {len(turns)} turns")

    print("\nLatency per turn (s)")
    print(f"  p50 {pct(lat, 50):.2f}  p90 {pct(lat, 90):.2f}  p95 {pct(lat, 95):.2f}  "
          f"p99 {pct(lat, 99):.2f}  max {max(lat):.2f}  mean {statistics.mean(lat):.2f}")
    for limit in (10, 30):
        k = sum(x > limit for x in lat)
        print(f"  turns > {limit} s: {k} ({k / n:.0%})")

    submit = [t["t_end"] for t in ok if t.get("ref")]
    other = [t["t_end"] for t in ok if not t.get("ref")]
    print(f"  submit turn p50 {pct(submit, 50):.2f} vs other turns p50 {pct(other, 50):.2f}")

    errors = Counter(t["status"] for t in turns if t["status"] != "ok")
    print(f"\nErrors: {len(turns) - len(ok)} of {len(turns)} turns "
          f"({(len(turns) - len(ok)) / len(turns):.1%}) {dict(errors) or ''}")

    sub = [c for c in convs if c["submitted"]]
    found = sum(1 for v in verify if v["found"] is True)
    print(f"\nSubmitted: {len(sub)} of {len(convs)} ({len(sub) / len(convs):.0%}); "
          f"found by lookup: {found} of {len(verify)}")
    faq = [t["faq_ok"] for t in turns if t["faq_ok"] is not None]
    print(f"FAQ answers with expected facts: {sum(faq)} of {len(faq)}")

    dur = [c["duration_s"] for c in convs if "duration_s" in c]
    tpc = [c["turns"] for c in convs if "turns" in c]
    extra = sum(1 for t in turns if t["user"].startswith(("Yes, please submit it now", "Please go ahead")))
    print(f"\nConversations: duration p50 {pct(dur, 50):.1f} s, p95 {pct(dur, 95):.1f} s; "
          f"{statistics.mean(tpc):.1f} turns on average; {extra} extra 'please submit' turns")
    for c in convs:
        if not c["submitted"]:
            last = [t for t in turns if t["tag"] == c["tag"]][-1]
            print(f"  not submitted: {c['conv']} wave {c['rep']}: {last['answer'][:100]!r}")

    if meta["reps"] > 1:
        print("\nPer wave (s)")
        waves = defaultdict(list)
        for t in ok:
            waves[t["rep"]].append(t["t_end"])
        for w, xs in sorted(waves.items()):
            print(f"  wave {w}: p50 {pct(xs, 50):.2f}  p95 {pct(xs, 95):.2f}")

    if meta["concurrency"] > 1:
        # how many turns were running when each turn was sent
        spans = [(t["ts"], t["ts"] + (t["t_end"] or t["t_fail"])) for t in turns]
        groups = defaultdict(lambda: [0, 0])
        for t in ok:
            running = sum(1 for a, b in spans if a <= t["ts"] < b)
            key = "<= 8" if running <= 8 else str(running)
            groups[key][0] += 1
            groups[key][1] += t["t_end"] > 30
        print("\nTurns > 30 s by number of turns in flight when sent")
        for key in sorted(groups, key=lambda k: -1 if k == "<= 8" else int(k)):
            total, slow = groups[key]
            print(f"  {key:>4}: {slow} of {total} ({slow / total:.0%})")

        start = min(t["ts"] for t in turns)
        slow_at = sorted(round(t["ts"] - start) for t in ok if t["t_end"] > 30)
        print(f"\nSeconds since start when turns > 30 s were sent: {slow_at}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results/mcp_load.jsonl")
