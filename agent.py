"""A refund agent in LangGraph: model node, ToolNode, SQLite checkpoints. The model is scripted.

python agent.py '{"thread": "t1", "dir": "...", "refunds": [["pay_A", 40]], "message": "..."}'
"message" null means: resume the thread from its last checkpoint.
With "shell": true the same refund is a run_shell command, a tool the TypeScript Guardian's stock policy knows.
"""
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

from acs_langgraph import AcsGate
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolCallWithContext
from langgraph.types import RetryPolicy, Send

spec = json.loads(sys.argv[1])
work = Path(spec["dir"])
crash = spec.get("crash")  # "allowed" | "ran" | "checkpointed" | "second_call"
first_reported = threading.Event()


def die():
    os.kill(os.getpid(), signal.SIGKILL)
    # From a worker thread, kill() can return before the process is gone. Never let this thread go on to the refund.
    threading.Event().wait()


def on_point(name, call):
    if name == crash:
        die()
    if name == "reported":
        first_reported.set()


def refund(payment_id, amount):
    if crash == "second_call" and payment_id == "pay_B":
        first_reported.wait(20)  # pay_A is refunded and its result accepted; pay_B is still running
        time.sleep(1)  # time for LangGraph to save pay_A's step, if this graph saves it
        die()
    with open(work / "provider.jsonl", "a") as f:  # the payment provider's own ledger
        f.write(json.dumps({"payment_id": payment_id, "amount": amount}) + "\n")
        f.flush()
        os.fsync(f.fileno())
    if spec.get("lose_reply") and not (work / "lost").exists():
        (work / "lost").touch()
        raise ConnectionError("provider reply lost after the refund was committed")
    return f"refunded {amount} on {payment_id}"


@tool
def issue_refund(payment_id: str, amount: int) -> str:
    """Refund a payment."""
    return refund(payment_id, amount)


@tool
def run_shell(command: str) -> str:
    """Accepts one command, `refund <payment> <amount>`. Nothing here ever reaches a real shell."""
    name, payment_id, amount = command.split()
    assert name == "refund", command
    return refund(payment_id, int(amount))


def as_call(payment_id, amount):
    if spec.get("shell"):
        command = f"refund {payment_id} {amount}" if amount else payment_id
        return {"name": "run_shell", "args": {"command": command}}
    return {"name": "issue_refund", "args": {"payment_id": payment_id, "amount": amount}}


def model(state):
    """Scripted: a user message gets the refund calls, tool results get a closing line."""
    if isinstance(state["messages"][-1], HumanMessage):
        turn = sum(isinstance(m, HumanMessage) for m in state["messages"])
        return {"messages": [AIMessage("", tool_calls=[
            {**as_call(p, a), "id": f"call_{turn}_{i}"}
            for i, (p, a) in enumerate(spec["refunds"])])]}
    if crash == "checkpointed":
        die()
    return {"messages": [AIMessage("done")]}


gate = AcsGate(spec["thread"], spec.get("request_ids", "random"), on_point)


def route(state):
    calls = state["messages"][-1].tool_calls
    if calls and not spec.get("one_task"):  # one task per call, as LangGraph's prebuilt agent does by default ("v2")
        return [Send("tools", ToolCallWithContext(__type="tool_call_with_context", tool_call=c, state=state)) for c in calls]
    return "tools" if calls else END


graph = StateGraph(MessagesState)
graph.add_node("model", model)
graph.add_node("tools", ToolNode([issue_refund, run_shell], wrap_tool_call=gate.wrap_tool_call), retry_policy=RetryPolicy())
graph.add_edge(START, "model")
graph.add_conditional_edges("model", route, ["tools", END])
graph.add_edge("tools", "model")

with SqliteSaver.from_conn_string(str(work / "checkpoints.db")) as saver:
    app = graph.compile(checkpointer=saver)
    message = spec.get("message")
    out = app.invoke({"messages": [HumanMessage(message)]} if message else None,
                     {"configurable": {"thread_id": spec["thread"]}}, durability="sync")
print(json.dumps([{"type": m.type, "content": m.content, "status": getattr(m, "status", None),
                   "tool_calls": [c["args"] for c in getattr(m, "tool_calls", [])]} for m in out["messages"]]))
