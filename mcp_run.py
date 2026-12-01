#!/usr/bin/env python3
"""Load-test driver for an Agentplace agent through its documented MCP endpoint.

Endpoint: https://<agent-id>.run.agentplace.io/mcp  (MCP Streamable HTTP, no auth on a public agent)
Tools used: createSession, askAgent(message, sessionId)

Each conversation = one MCP client session + one agent sessionId, turns sent one by one.
Latency = askAgent tools/call round trip (the tool returns only once the agent's turn is done).
Output: one JSON line per turn, conversation and verification (see analyze.py).

Usage: python3 mcp_run.py --host <agent-id>.run.agentplace.io --reps 5 --concurrency 10 --out results/mcp.jsonl
Standard library only.
"""
import argparse, json, re, time, uuid, threading, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUBMIT_RE = re.compile(r"REQUEST SUBMITTED:\s*(SC-[A-Z0-9]{6})")
FOUND_RE = re.compile(r"REQUEST (FOUND|NOT FOUND):\s*(SC-[A-Z0-9]{6})")
FAIL_RE = re.compile(r"REQUEST FAILED", re.I)
NUDGES = ["Yes, please submit it now.", "Please go ahead and submit the request."]
LOCK = threading.Lock()


class McpError(Exception):
    def __init__(self, kind, msg):
        super().__init__(msg); self.kind = kind


class Mcp:
    def __init__(self, url, timeout):
        self.url, self.timeout, self.sid, self.n = url, timeout, None, 0

    def _post(self, body, expect_reply=True):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["mcp-session-id"] = self.sid
        req = urllib.request.Request(self.url, json.dumps(body).encode(), h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                self.sid = r.headers.get("mcp-session-id") or self.sid
                raw = r.read().decode()
        except urllib.error.HTTPError as e:
            raise McpError(f"http_{e.code}", e.read().decode()[:300])
        except (TimeoutError, OSError) as e:
            raise McpError("timeout" if "timed out" in str(e) else "conn_error", repr(e)[:300])
        if not expect_reply:
            return None
        msgs = [json.loads(l[5:]) for l in raw.splitlines() if l.startswith("data:")] or [json.loads(raw)]
        msg = next((m for m in msgs if m.get("id") == body.get("id")), msgs[-1])
        if "error" in msg:
            raise McpError("rpc_error", json.dumps(msg["error"])[:300])
        return msg["result"]

    def initialize(self):
        self._post({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "loadtest", "version": "1.0"}}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_reply=False)

    def call(self, name, args):
        self.n += 1
        res = self._post({"jsonrpc": "2.0", "id": self.n, "method": "tools/call",
                          "params": {"name": name, "arguments": args}})
        text = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        if res.get("isError"):
            raise McpError("tool_error", text[:300])
        return text


def write(out, rec):
    with LOCK:
        out.write(json.dumps(rec) + "\n"); out.flush()


def run_conversation(args, conv, rep, run_id, out):
    tag = f"{run_id}-{conv['id']}-r{rep}"
    fill = {"name": f"LoadTest {tag}", "email": f"loadtest+{tag.lower()}@example.com"}
    base = {"run_id": run_id, "conv": conv["id"], "rep": rep, "tag": tag}
    t_conv = time.perf_counter()
    m = Mcp(args.url, args.timeout)
    try:
        t = time.perf_counter()
        m.initialize()
        sid = json.loads(m.call("createSession", {}))["sessionId"]
        connect_s = time.perf_counter() - t
    except Exception as e:
        rec = {**base, "kind": "conversation", "status": getattr(e, "kind", "connect_error"),
               "error": str(e)[:300], "submitted": False, "ref": None}
        write(out, rec); print(f"[{tag}] setup failed {e}", flush=True); return rec
    base["session"] = sid
    submitted, ref, conv_status, n = False, None, "ok", 0
    turns, i = list(conv["turns"]), 0
    while i < len(turns):
        spec = turns[i]
        text = spec["user"].format(**fill)
        ts, t0 = time.time(), time.perf_counter()
        status, err, answer = "ok", None, ""
        try:
            answer = m.call("askAgent", {"message": text, "sessionId": sid})
            answer = re.sub(r"\n?\[Session: [^\]]+\][^\n]*", "", answer).strip()
            if not answer:
                status, err = "empty_answer", "no text returned"
        except McpError as e:
            status, err = e.kind, str(e)
        dt = time.perf_counter() - t0
        n += 1
        hit = all(k.lower() in answer.lower() for k in spec["expect"]) if spec.get("expect") else None
        mm = SUBMIT_RE.search(answer)
        write(out, {**base, "kind": "turn", "turn": n, "user": text, "connect_s": connect_s, "ts": ts,
                    "t_end": dt if status == "ok" else None, "t_fail": dt if status != "ok" else None,
                    "status": status, "error": err, "answer": answer,
                    "faq_ok": hit, "ref": mm.group(1) if mm else None})
        print(f"[{tag}] t{n} {status:<12} e2e={dt:6.2f}s {answer[:70]!r}", flush=True)
        if status != "ok":
            conv_status = status; break
        if mm:
            submitted, ref = True, mm.group(1); break
        if FAIL_RE.search(answer):
            conv_status = "request_failed"; break
        nudges = len(turns) - len(conv["turns"])
        if spec.get("submit") and nudges < len(NUDGES):
            turns.append({"user": NUDGES[nudges], "submit": True})
        i += 1
    rec = {**base, "kind": "conversation", "status": conv_status, "submitted": submitted, "ref": ref,
           "turns": n, "duration_s": time.perf_counter() - t_conv}
    write(out, rec)
    print(f"[{tag}] DONE status={conv_status} submitted={submitted} ref={ref}", flush=True)
    return rec


def verify(args, run_id, ref, out):
    m = Mcp(args.url, args.timeout)
    try:
        m.initialize()
        ans = m.call("askAgent", {"message": f"check request {ref}"})  # fresh agent session
        f = FOUND_RE.search(ans)
        found, err = ((f.group(1) == "FOUND") if f else None), None
    except Exception as e:
        ans, found, err = "", None, str(e)[:200]
    write(out, {"kind": "verify", "run_id": run_id, "ref": ref, "found": found, "error": err,
                "answer": ans[:200]})
    print(f"[verify {ref}] found={found}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--concurrency", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--only", default=None)
    ap.add_argument("--out", default=str(HERE / "results" / "mcp.jsonl"))
    args = ap.parse_args()
    args.url = f"https://{args.host}/mcp"
    convs = json.loads((HERE / "conversations.json").read_text())
    if args.only:
        convs = [c for c in convs if c["id"] in set(args.only.split(","))]
    run_id = "mcp" + time.strftime("%m%d%H%M")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with open(args.out, "a") as out, ThreadPoolExecutor(args.concurrency) as pool:
        write(out, {"kind": "meta", "run_id": run_id, "host": args.host, "interface": "mcp",
                    "reps": args.reps, "concurrency": args.concurrency, "started": t0})
        results = []
        for rep in range(1, args.reps + 1):
            print(f"=== rep {rep}/{args.reps} ===", flush=True)
            results += list(pool.map(lambda c: run_conversation(args, c, rep, run_id, out), convs))
        write(out, {"kind": "meta_end", "run_id": run_id, "wall_s": time.time() - t0})
        refs = [r["ref"] for r in results if r.get("ref")]
        print(f"=== verifying {len(refs)} reference ids ===", flush=True)
        list(ThreadPoolExecutor(5).map(lambda r: verify(args, run_id, r, out), refs))
    print(f"done in {time.time() - t0:.0f}s -> {args.out}")


if __name__ == "__main__":
    main()
