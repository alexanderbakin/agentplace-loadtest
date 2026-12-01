# Report: Agentplace agent under load

## Setup

| | |
|---|---|
| Agent | Spoke & Chain, a fictional bike shop: 10 FAQs plus test-request intake ([agent_brief.md](agent_brief.md)) |
| Model | GPT-6 Luna (free tier) |
| Interface | MCP over Streamable HTTP, tools `createSession` and `askAgent` |
| Workload | 10 scripted conversations of 3–4 turns: FAQs → details → confirm. Up to 2 extra "please submit" turns if the agent asks again. |
| Runs | Baseline: concurrency 1 × 1 wave. Load: concurrency 10 × 5 waves. |
| Client | One machine, 1 Dec 2026, about 6 min in total |

## Results

| | Baseline | Load |
|---|---|---|
| Conversations / turns | 10 / 39 | 50 / 190 |
| p50 / p90 / p95 / p99 (s) | 2.34 / 3.33 / 3.72 / 5.21 | 2.68 / 43.3 / 45.0 / 49.0 |
| Max (s) | 5.3 | 50.1 |
| Turns > 30 s | 0 | 27 |
| Error rate | 0 % | 0 % |
| Submitted, verified in storage | 9/10 | 48/50 |
| FAQ answers correct | 16/16 | 80/80 |
| Conversation duration, p50 / p95 (s) | 10.7 / 14.0 | 47.0 / 56.6 |

**Load run, per wave:**

| Wave | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| p50 (s) | 2.5 | 3.0 | 2.7 | 2.5 | 2.5 |
| p95 (s) | 7.4 | 24.6 | 45.3 | 49.0 | 45.1 |

**Load run, slow turns (> 30 s):**

| In flight when sent | ≤ 8 | 9 | 10 |
|---|---|---|---|
| Share of turns > 30 s | 6 % | 6 % | 20 % |

| Seconds since start | 23 | 59–64 | 113–120 | 177–181 |
|---|---|---|---|---|
| Slow turns sent | 1 | 10 | 10 | 6 |

## Findings

- **The median is stable and the tail isn't.** The p50 rose from 2.3 to 2.7 s, but the p95 rose from 3.7 to 45 s.
- **The slow turns come in bursts about 60 s apart, mostly while 10 requests are in flight.** Most likely a per-minute rate limit or queue on the free tier. This is inferred; the platform doesn't document it.
- **Nothing failed** in 229 turns.
- **The 3 missed submissions are the agent asking to clarify a date** ("1 or 8 December?"), which the script doesn't answer. It isn't a load effect: one happened in the baseline.

**Each finding explained**

**The median is stable and the tail isn't.** The median (p50) is the reply time that half of the replies beat. It barely moved under load, so a typical reply is still about as fast as with no load. The p95 is the time that 95 % of replies beat, and it went from 3.7 s to 45 s. Under load, 80 % of replies still came within 10 s, but 27 of 190 (14 %) took 30–50 s. In a single chat, a user can get one answer almost at once and the next only after most of a minute. The average (about 9.5 s) hides this, which is why the report uses percentiles.

**The slow turns come in bursts about 60 s apart.** If the model were simply overloaded, every reply would slow down a little. Instead, the slow replies arrive in groups, at about 60, 115 and 180 s into the run, with normal replies in between. They also need sustained traffic: the first wave was almost unaffected. That pattern usually comes from a per-minute rate limit: once the quota for the current minute is used up, further requests wait until the next minute starts. The platform doesn't document such a limit, so this is a hypothesis to confirm (Scaling, step 1).

**Nothing failed.** Across all 229 replies there were no HTTP errors, no protocol errors, no timeouts and no empty answers. Under this load the agent is slow at times but reliable.

**The 3 missed submissions are clarifying questions.** In each one, the agent didn't submit because the date was ambiguous. For example, "next Tuesday" could mean 1 or 8 December, so it asked. The script doesn't answer follow-up questions, so the conversation ended without a reference. One of the three happened in the baseline with no load, so this is the agent's behaviour, not a capacity problem. A real user would simply answer the question.

## Scaling

1. Find the limit: steps of concurrency 2/4/6/8, plus constant rates of 5, 10 and 15 requests/min. Compare with a paid model.
2. Smooth bursts with a client-side queue or token bucket, and show a "still working" state after 5 s.
3. Fewer turns per conversation: treat one "yes" as final, and confirm ambiguous dates in the read-back.
4. Move the storage write off the reply path; the submit turn is about 1 s slower than the others.
5. Re-run the same suite after every change and compare p95 and the share of turns over 30 s.

**Each step explained**

**1. Find the limit.** Every other fix depends on what causes the slow replies. Re-running at 2, 4, 6 and 8 simultaneous conversations shows whether the limit counts requests in progress. Sending a fixed number of requests per minute (5, 10, 15) shows whether it counts requests per minute. Running the same test on a paid model shows whether the limit belongs to the free tier and whether upgrading is cheaper than working around it.

**2. Smooth bursts.** If the limit is per minute, sending requests faster than it allows only makes them wait in the platform's queue. A small queue in front of the agent (a token bucket) lets requests through at a steady rate, so waits are short and predictable instead of occasional 45 s stalls. Showing a "still working" message after 5 s makes the remaining waits easier to accept.

**3. Fewer turns per conversation.** Each message is another request against the same limit. Conversations averaged about 4 messages, so removing one cuts the load by about a quarter for the same number of users. Two easy cuts: treat the first clear "yes" as final instead of asking again, and resolve unclear dates in the summary ("Tuesday 1 December, correct?") instead of in a separate question.

**4. Move the storage write off the reply path.** The submit message waits for the request to be saved and read back, which makes it about 1 s slower than other replies (median 2.9 s against 1.9 s with no load). The agent could confirm at once and save in the background, with a separate check that every saved reference exists.

**5. Re-run the same suite after every change.** A fix can only be judged against the same conversations, the same concurrency and the same metrics. The numbers to compare are the p95 and the share of replies over 30 s, because those are what got worse under load, while the median barely moved.

## Monitoring

| Signal | Alert when |
|---|---|
| Latency p95 | > 10 s for 5 min |
| Share of turns > 30 s | > 2 % over 15 min |
| Error rate, by type | > 1 % over 15 min |
| Submitted share | 10 points below the 7-day baseline |
| References confirmed vs. stored (daily reconciliation) | Any mismatch |
| Synthetic probe conversation, every 5 min | Fails, or takes > 10 s |
| Credit balance | Any spend on a free model |

## Limits

- Small sample: one load run, 229 turns. Tail percentiles are noisy.
- One client, one region, about 6 minutes. No soak, time-of-day or regional coverage.
- Closed waves of at most 10 conversations; not an open-arrival or breaking-point test.
- MCP returns plain text, so it measures the agent and not the end-user web page.
- Scripted happy-path conversations in English. The script doesn't answer clarifying questions, so the submitted share is a lower bound.
- FAQ correctness is a keyword check.
- The rate limit is inferred, not documented.
- The credit balance fell from 1,000 to 881 over the session, although GPT-6 Luna is listed as free ([pricing](https://agentplace.io/pricing)). The cause wasn't isolated.
