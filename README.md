# LangGraph behind an ACS Guardian

What happens when a LangGraph agent's tool calls go through an [Agent Control Standard](https://github.com/GenAI-Security-Project/agent-control-standard) (ACS) Guardian, and either side dies halfway.

```bash
./run.sh
```

The first run installs LangGraph 1.3.6 and `acs-adapters` 0.1.6 from ACS commit `bcefa01`. It needs [uv](https://docs.astral.sh/uv/), and no model or API key. It runs 19 scenarios five times each, writes `results/`, and exits non-zero if any run differs from the expected outcome. That takes about 2 to 5 minutes, because every run starts and kills real processes. For a quick look, `./run.sh 1 crash_after_tool` runs one scenario once.

## What it found

1. **Decisions hold.** Deny, modify, a late answer and a Guardian that dies while deciding all end the way ACS says. Without a decision, the refund doesn't run unless the agent and the Guardian both opt into `proceed`.
2. **A restart repeats an approved call, and the Guardian can't see that it is a repeat.** LangGraph re-runs an unfinished node, which its docs call at-least-once. The repeat reaches the Guardian as a new request with a new `request_id`, and it is allowed again. The refund runs twice.
3. **This happens even when the Guardian already accepted a success result for that call.** With two calls in one turn, a crash in the second repeats the first.
4. **Reusing the `request_id` doesn't solve it.** The Guardian refuses the repeat as a replay (`-32005`), but it also refuses it when the first attempt never ran.

All results are in [results/table.md](results/table.md). Every envelope of every run is next to it.

## How it is built

| File | What it does |
|---|---|
| `acs_langgraph.py` | Maps LangGraph's `ToolNode(wrap_tool_call=...)` hook onto ACS steps. The handshake, signing, timeout and fail posture are ACS's own `acs.client`. |
| `agent.py` | The LangGraph agent: a scripted model, one refund tool and SQLite checkpoints. It can kill itself at an exact point. |
| `guardian.py` | ACS's example Guardian with a small refund policy in `evaluate_step`. |
| `run.py` | Starts the processes, records every envelope through a proxy, causes the faults and checks the outcome. |

## What it does not show

- It isn't an ACS adapter and makes no conformance claim. It sends `sessionStart`, `toolCallRequest` and `toolCallResult`, and nothing else.
- The model is scripted, and the payment provider is a local file.
- ASK and DEFER, async tools, subgraphs, LangGraph Platform, other checkpointers, and the TypeScript and Go Guardians are untested.
- `x_effect_key`, in the three `key_` scenarios, is not an ACS field. It is there to show what one stable id would change.
