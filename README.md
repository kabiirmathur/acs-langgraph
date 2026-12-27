# LangGraph behind an ACS Guardian

What happens when a LangGraph agent's tool calls go through an [Agent Control Standard](https://github.com/GenAI-Security-Project/agent-control-standard) (ACS) Guardian, and either side dies halfway.

```bash
./run.sh
```

It needs [uv](https://docs.astral.sh/uv/), git and npm, and no model or API key. The first run downloads about 400 MB into this folder: LangGraph 1.3.6, `acs-adapters` 0.1.6, and the TypeScript reference Guardian with Bun, all pinned to ACS commit `bcefa01`. It runs 34 scenarios five times each, writes `results/`, and exits non-zero if any run differs from the expected outcome. That takes about 3 to 5 minutes, because every run starts and kills real processes. For a quick look, `./run.sh 1 ref_retry_after_tool` runs one scenario once.

## What it found

When a thread is resumed after a crash, LangGraph runs an unfinished tool call again. The Guardian is then asked twice about one call. This shim numbers the second request by three rules, modelled on ACS's shipped adapters. None gives exactly one refund in both cases:

| `request_id` rule in this shim, modelled on | Agent killed before the refund ran | Agent killed after it ran |
|---|---|---|
| [Claude Code adapter](https://github.com/GenAI-Security-Project/agent-control-standard/blob/bcefa01fbc163036ed94530bab55aa8aa99ae579/adapters/src/acs/integrations/claude_code/adapter.py#L189-L193): derived from the call id. The Cursor and Codex adapters derive it too | `-32005`, **0 refunds** | `-32005`, 1 refund, and the agent is told the outcome is unknown |
| [TypeScript shim](https://github.com/GenAI-Security-Project/agent-control-standard/blob/bcefa01fbc163036ed94530bab55aa8aa99ae579/reference-implementations/agt/packages/host-adapter/src/govern-step.ts#L905-L945): derived, then one retry with a random id | allowed, 1 refund | allowed, **2 refunds** |
| [NAT adapter](https://github.com/GenAI-Security-Project/agent-control-standard/blob/bcefa01fbc163036ed94530bab55aa8aa99ae579/adapters/src/acs/integrations/nat/adapter.py#L905-L912): random for every attempt | allowed, 1 refund | allowed, **2 refunds** |

- The Guardian receives the same envelopes in both, apart from ids, timestamps and signatures, so it can't choose correctly either.
- The results are the same on the TypeScript reference Guardian and the Python example Guardian. simin-yuan [reran the twelve crash scenarios](https://github.com/GenAI-Security-Project/agent-control-standard/issues/434#issuecomment-8096597902) at `dde1417` independently and got the same table on both. Neither Guardian breaks the specification: §10.3 says to reject a duplicate `request_id`, §17.1 says to retry with a new one, and [Trace](https://github.com/GenAI-Security-Project/agent-control-standard/blob/bcefa01fbc163036ed94530bab55aa8aa99ae579/docs/spec/trace/events.md?plain=1#L49) counts each retry as its own request. I found nothing that links the attempts.
- After an earlier allow, `-32005` only says the Guardian has seen the request before. It doesn't say whether the tool ran, so a host should report the outcome as unknown. Up to commit `dde1417` this shim said "Blocked, the tool did not run", which was wrong in the right-hand column and could lead an agent or a person to issue the refund again. [simin-yuan pointed this out](https://github.com/GenAI-Security-Project/agent-control-standard/issues/434#issuecomment-8096597902). `run.py` now checks the wording.
- The other refusals had the same fault up to commit `5debd03`. If the agent was killed after the refund and the Guardian was down on resume, the agent was told "the tool did not run". The message now speaks only for the current attempt and says to check earlier ones (`crash_after_tool_outage`). Up to the same commit, a call whose arguments the tool refused was reported to the Guardian as a success (`invalid_args`).
- A lost provider reply does the same without a crash, when the tool node has a `RetryPolicy()`, which LangGraph leaves off by default.
- With LangGraph's default layout, one task per call, a call whose result was already accepted is not repeated once LangGraph has saved it. With all calls in one task, it is.
- Deny, modify, a late answer and a Guardian that dies while deciding all keep the original call from running. A late call runs only when the agent and the Guardian both opt into `proceed`.

The fix on the tool's side is the one LangGraph documents: an idempotency key at the provider.

All results are in [results/table.md](results/table.md). Every envelope of every run is next to it.

## How it is built

| File | What it does |
|---|---|
| `acs_langgraph.py` | Maps LangGraph's `ToolNode(wrap_tool_call=...)` hook onto ACS steps, with the three `request_id` rules. The handshake, signing, timeout and fail posture are ACS's own `acs.client`. |
| `agent.py` | The LangGraph agent: a scripted model, a refund tool and SQLite checkpoints. It can kill itself at an exact point. |
| `reference.sh` | Fetches the TypeScript reference Guardian. It runs unmodified, with its stock policy. |
| `guardian.py` | ACS's example Guardian with a small refund policy in `evaluate_step`. |
| `run.py` | Starts the processes, records every envelope through a proxy, causes the faults and checks the outcome. |

## What it does not show

- It isn't an ACS adapter and makes no conformance claim. It sends `sessionStart`, `toolCallRequest` and `toolCallResult`, and nothing else.
- The model is scripted, and the payment provider is a local file.
- The shipped adapters don't run here, only their `request_id` rules. Whether their own hosts ask again after a crash isn't shown. The NAT adapter also opens a new session per run, and this shim keeps one session per thread.
- Checkpoints are written with `durability="sync"`. LangGraph's default is `"async"`.
- The reference Guardian's stock policy refuses tools it doesn't know, so in the `ref_` scenarios the refund is a `run_shell` command, `refund pay_A 40`. It never reaches a real shell.
- That Guardian reads `ACS_HMAC_SECRET` as base64, and `acs.client` uses its raw bytes. `run.py` gives each one the same key in its own spelling.
- ASK and DEFER, async tools, subgraphs, LangGraph Platform, other checkpointers and the Go Guardian are untested.
