# Agentplace agent load test (MCP)

A baseline load test of an Agentplace AI agent (free model GPT-6 Luna), run through the agent's MCP endpoint.

**Task:** build an agent with 10 FAQs that collects a test request → script 10 conversations × 5 runs → report latency, error rate and submitted share → propose scaling and monitoring, and state the limits.

- **Agent:** https://s0mgr4o7jeax.run.agentplace.io
- **MCP endpoint:** `https://s0mgr4o7jeax.run.agentplace.io/mcp`
- **Full results:** [REPORT.md](REPORT.md)

## Results

| | Concurrency 1 | Concurrency 10 × 5 waves |
|---|---|---|
| Turns | 39 | 190 |
| Median latency | 2.3 s | 2.7 s |
| p95 latency | 3.7 s | 45.0 s |
| Error rate | 0 % | 0 % |
| Submitted (verified in storage) | 9/10 | 48/50 |

## How it works

1. The script opens a new chat with the agent.
2. It sends the scripted messages one by one and times each answer.
3. The last message asks the agent to submit; the agent replies with a reference like `SC-7K2QXB`.
4. After the run, the script asks the agent about each reference to confirm it was saved.
5. `analyze.py` turns the recorded timings and answers into the results above.

## Research

| Step | Question | Finding → decision |
|---|---|---|
| 1. Model the system | What is being measured? | Agent = LLM + instructions + tools. Treat it as a stateful API with slow, variable responses → measure percentiles, not averages. |
| 2. Make it testable | How does `mcp_run.py` know a request succeeded? | Fixed reply `REQUEST SUBMITTED: SC-…` plus a lookup command. Built-in customer records weren't available on this account → used the agent's own key-value store, with a read-back after every write. |
| 3. Find an interface | How can `mcp_run.py` reach the agent? | Preview requires a signed-in session. Published agents expose MCP ([docs](https://agentplace.io/docs/integrations/connect-other-ai-agents)) → publish the agent and drive load over JSON-RPC (`initialize` → `createSession` → `askAgent`). |
| 4. Design the load | What traffic, and what to report? | 10 conversations covering all FAQs plus intake. A baseline at concurrency 1, then load at concurrency 10 × 5 waves. Raw JSONL per turn, so every number can be recalculated. |
| 5. Validate the harness | Are failures real or artefacts of `mcp_run.py`? | The FAQ check rejected correct answers ("two working days" vs "2") → match facts that are phrased consistently. The nudge counter miscounted → count only turns `mcp_run.py` added beyond the script. |
| 6. Explain the tail | Why is p50 flat while p95 is 12× higher? | Sliced the data by concurrency and by time → slow turns cluster about 60 s apart at 10 in flight → likely a per-minute limit. The misses turned out to be clarifying questions, not errors. |

**Each step explained**

**1. Model the system.** An agent is a language model that follows written instructions and can call tools (here, saving and looking up a request). Each reply takes a few seconds, and the time varies a lot from one reply to the next. So the agent is measured like any slow API: by percentiles. The median shows the typical wait, and the p95 shows the slowest 5 % of replies, which an average would hide.

**2. Make it testable.** `mcp_run.py` can't judge free text, so the agent was told to end every successful submission with the exact line `REQUEST SUBMITTED: SC-XXXXXX`, which the script finds with a regular expression. An agent can also claim success without saving anything, so the agent answers `check request SC-…` with `FOUND` or `NOT FOUND`. The platform's built-in customer records couldn't be enabled on this account, so the agent saves requests in its own key-value store and reads each one back before confirming it.

**3. Find an interface.** The chat preview in the editor only works for a signed-in user, so a script can't use it. A published agent also offers an MCP endpoint: a documented API that programs use to talk to the agent, using JSON messages over HTTP. `mcp_run.py` makes three calls: `initialize` opens a connection, `createSession` starts a new chat, and `askAgent` sends one message and returns only when the agent's whole reply is ready. That makes the duration of one `askAgent` call the latency a user would see. The agent is published publicly, with no sign-in required, so both the chat page and the MCP endpoint are open.

**4. Design the load.** There are 10 scripted conversations. Together their questions cover all 10 FAQs, and each conversation then gives booking details and confirms them. Each run uses a unique name and email, so submissions can't be confused with each other. The baseline sends one conversation at a time, which shows how fast the agent is with no other traffic. The load run sends 10 conversations at once, 5 times in a row: 50 conversations. Every reply is saved as one line of JSON, so every number in the report can be recalculated from the files in `results/`.

**5. Validate the harness.** Before trusting the results, the raw answers behind every failed check were read by hand. Two problems were in `mcp_run.py`, not in the agent. First, the FAQ check expected the text "2" for repair time, but the agent wrote "two working days". The check now looks for "working days", which the agent always writes the same way. Second, when the agent asks "shall I submit?" again after the user has confirmed, `mcp_run.py` sends up to two extra "please submit" messages, and the code that counted those was wrong. Both were fixed before the final runs.

**6. Explain the tail.** Under load, the median barely changed (2.3 → 2.7 s) while the p95 grew from 3.7 to 45 s, so most replies stayed fast and a few became very slow. To find out why, the slow replies were grouped two ways. By how many requests were running when each was sent: 20 % were slow at 10 running, compared with 6 % at 8 or fewer. By time since the start of the run: they clustered at about 60, 115 and 180 s. Slowdowns that repeat every minute point to a per-minute rate limit. The 3 conversations that didn't submit were checked the same way: in each, the agent was asking which date the user meant.

## Run

Requires Python 3 and the standard library only.

Run the load test:

```bash
python3 mcp_run.py --host s0mgr4o7jeax.run.agentplace.io --reps 5 --concurrency 10 --out results/mcp_load.jsonl
```

Summarise a results file:

```bash
python3 analyze.py results/mcp_load.jsonl
```

| File | Contents |
|---|---|
| [mcp_run.py](mcp_run.py) | Load driver |
| [analyze.py](analyze.py) | Summary statistics |
| [conversations.json](conversations.json) | 10 scripted conversations with the facts each FAQ answer should contain |
| [agent_brief.md](agent_brief.md) | The brief the agent was built from |
| [results/](results/) | Raw JSONL from both runs |

## References

- [Agentplace: connecting AI clients to a published agent over MCP](https://agentplace.io/docs/integrations/connect-other-ai-agents)
- [MCP specification: Streamable HTTP transport](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)
