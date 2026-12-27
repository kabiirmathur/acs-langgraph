"""Runs every scenario, writes results/, and exits non-zero if any run differs from what is expected.

Each run gets its own ACS session, its own agent process and a small recording proxy in front of the Guardian.
Runs with the same Guardian settings share one Guardian process, except the runs that kill it. The proxy logs every envelope and causes the faults, so neither the Guardian nor the client is altered.
"""
import base64
import http.client
import http.server
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent
WORK, RESULTS = HERE / ".work", HERE / "results"
REPS = int(sys.argv[1]) if len(sys.argv) > 1 else 5
ONLY = sys.argv[2:]
SECRET = secrets.token_hex(32)
A, B = ["pay_A", 40], ["pay_B", 60]
REQ, RES = "steps/toolCallRequest", "steps/toolCallResult"
REF = {"reference": True}  # the TypeScript reference Guardian with its stock policy, both unmodified
OPEN = {"ACS_DEFAULT_DENY": "0"}
OPEN_G = {"ACS_ON_DECISION_FAILURE": "proceed"}

# name: (what it shows, options, expected {effects, tool messages' status, tool envelopes on the wire})
# Wire shorthand: Q = toolCallRequest, R = toolCallResult, then the answer.
SCENARIOS = {
    "allow": ("allow", {}, [40], ["success"], "Q:allow R:allow"),
    "deny": ("deny", {"refunds": [["pay_A", 5000]]}, [], ["error"], "Q:deny"),
    "modify": ("modify, amount 500 to 100", {"refunds": [["pay_A", 500]]}, [100], ["success"], "Q:modify R:allow"),
    "invalid_args": ("allow, then the tool refuses the arguments: payment_id is a number",
                     {"refunds": [[5, 40]]}, [], ["error"], "Q:allow R:allow"),
    "timeout_default": ("answer held past the 5 s limit, default posture", {"hold": REQ}, [], ["error"], "Q:late"),
    "timeout_agent_open": ("same, agent opts into proceed, Guardian says deny",
                           {"hold": REQ, "agent_env": OPEN}, [], ["error"], "Q:late"),
    "timeout_both_open": ("same, agent and Guardian both say proceed",
                          {"hold": REQ, "agent_env": OPEN, "guardian_env": OPEN_G}, [40], ["success"], "Q:late R:allow"),
    "guardian_dies_deciding": ("Guardian killed while deciding",
                               {"kill_guardian": "deciding", "guardian_env": {"LAB_SLOW_S": "2"}},
                               [], ["error"], "Q:none"),
    "guardian_dies_after_allow": ("Guardian killed after allow, while the tool runs",
                                  {"kill_guardian": "answered"}, [40], ["error"], "Q:allow R:none"),
    "guardian_down_at_start": ("Guardian down for the first message, up for the second",
                               {"outage_first": True}, [], ["error", "error"], ""),
    "crash_checkpointed": ("agent killed after the tool step was checkpointed",
                           {"crash": "checkpointed"}, [40], ["success"], "Q:allow R:allow"),
    "crash_before_tool": ("agent killed after allow, before the tool ran",
                          {"crash": "allowed"}, [40], ["success"], "Q:allow Q:allow R:allow"),
    "crash_after_tool": ("agent killed after the tool ran, before the result was sent",
                         {"crash": "ran"}, [40, 40], ["success"], "Q:allow Q:allow R:allow"),
    "crash_second_call": ("two calls in one turn, agent killed in the second after the first was reported",
                          {"crash": "second_call", "refunds": [A, B]}, [40, 60], ["success", "success"],
                          "Q:allow Q:allow R:allow Q:allow R:allow"),
    "one_task_second_call": ("crash_second_call with both calls in one LangGraph task (not the prebuilt default)",
                             {"crash": "second_call", "refunds": [A, B], "one_task": True}, [40, 40, 60],
                             ["success", "success"], "Q:allow Q:allow Q:allow Q:allow R:allow R:allow R:allow"),
    "crash_after_tool_outage": ("agent killed after the tool ran, Guardian down when the thread is resumed",
                                {"crash": "ran", "outage_on_resume": True}, [40], ["error"], "Q:allow Q:none"),
    "reply_lost_retry": ("no crash: provider reply lost, tool node has a RetryPolicy()",
                         {"lose_reply": True}, [40, 40], ["success"], "Q:allow R:allow Q:allow R:allow"),
    "derived_before_tool": ("crash_before_tool, request_id derived from the call id",
                            {"crash": "allowed", "request_ids": "derived"}, [], ["error"], "Q:allow Q:-32005"),
    "derived_after_tool": ("crash_after_tool, request_id derived from the call id",
                           {"crash": "ran", "request_ids": "derived"}, [40], ["error"], "Q:allow Q:-32005"),
    "retry_before_tool": ("crash_before_tool, derived request_id, one retry with a random one after -32005",
                          {"crash": "allowed", "request_ids": "derived_retry"}, [40], ["success"],
                          "Q:allow Q:-32005 Q:allow R:allow"),
    "retry_after_tool": ("crash_after_tool, derived request_id, one retry with a random one after -32005",
                         {"crash": "ran", "request_ids": "derived_retry"}, [40, 40], ["success"],
                         "Q:allow Q:-32005 Q:allow R:allow"),
    "ref_allow": ("reference Guardian: allow", REF, [40], ["success"], "Q:allow R:allow"),
    "ref_deny": ("reference Guardian: stock policy denies `rm -rf /`", {**REF, "refunds": [["rm -rf /", 0]]},
                 [], ["error"], "Q:deny"),
    "ref_timeout": ("reference Guardian: answer held past 5 s; it declares proceed, the agent doesn't opt in",
                    {**REF, "hold": REQ}, [], ["error"], "Q:late"),
}
# The restart scenarios again, on the reference Guardian. The outcome has to be the same.
for _name in ("crash_checkpointed", "crash_before_tool", "crash_after_tool", "crash_second_call", "one_task_second_call",
              "reply_lost_retry", "derived_before_tool", "derived_after_tool", "retry_before_tool", "retry_after_tool"):
    _text, _options, *_expected = SCENARIOS[_name]
    SCENARIOS[f"ref_{_name}"] = (f"reference Guardian: {_text}", {**_options, **REF}, *_expected)


class Guardian:
    def __init__(self, env):
        self.env, self.process = env, None
        self.start()

    def start(self):
        self.process = subprocess.Popen([sys.executable, str(HERE / "guardian.py"), "--port", "0"], env=self.env,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        line = self.process.stdout.readline()
        assert line.startswith("ACS_GUARDIAN_LISTENING"), f"Guardian did not start: {line!r}"
        self.port = int(line.split("port=")[1])

    def kill(self):
        self.process.kill()
        self.process.wait()
        self.process.stdout.close()


class ReferenceGuardian(Guardian):
    """`bun run guardian` from reference-implementations/agt, as fetched by reference.sh."""

    def start(self):
        agt = HERE / ".reference/acs/reference-implementations/agt"
        logs = {"ACS_ENVELOPE_LOG": str(WORK / "ref-envelopes.jsonl"),
                "ACS_SESSION_CONTEXT_LOG": str(WORK / "ref-sessions.jsonl"),
                # Same key, other spelling: this Guardian reads ACS_HMAC_SECRET as base64, acs.client uses its raw bytes.
                "ACS_HMAC_SECRET": base64.b64encode(SECRET.encode()).decode()}
        self.process = subprocess.Popen([str(HERE / ".reference/bun/node_modules/.bin/bun"), "packages/guardian/src/main.ts"],
                                        env=self.env | logs | {"ACS_GUARDIAN_PORT": "0"}, cwd=agt,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        for line in self.process.stdout:
            if line.startswith("Guardian listening at"):
                self.port = int(line.split(":")[-1].split("/")[0])
            if line.startswith("Signature verification"):  # the last line it prints
                return
        raise RuntimeError("the reference Guardian did not start")


shared, shared_lock = {}, threading.Lock()


def shared_guardian(options, env):
    """One Guardian per set of settings, started on first use."""
    settings = options.get("guardian_env", {})
    with shared_lock:
        key = "reference" if options.get("reference") else json.dumps(settings)
        if key not in shared:
            shared[key] = (ReferenceGuardian if options.get("reference") else Guardian)(env | settings)
        return shared[key]


def start_proxy(guardian, options, log):
    lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            envelope = json.loads(body)
            method = envelope["method"]
            entry = {"request": envelope, "response": None, "delivered": False}
            with lock:
                log.append(entry)
            if method == REQ and options.get("kill_guardian") == "deciding":
                threading.Timer(0.5, guardian.kill).start()
            try:
                upstream = http.client.HTTPConnection("127.0.0.1", guardian.port, timeout=20)
                upstream.request("POST", "/acs", body, {"Content-Type": "application/json"})
                answer = upstream.getresponse()
                status, reply = answer.status, answer.read()
                upstream.close()
            except (OSError, http.client.HTTPException):
                self.close_connection = True  # Guardian gone: drop the connection with no answer
                return
            entry["response"] = json.loads(reply)
            if method == REQ and options.get("kill_guardian") == "answered":
                guardian.kill()
            if options.get("hold") == method:
                entry["held_s"] = 6
                time.sleep(6)
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)
                entry["delivered"] = "held_s" not in entry
            except OSError:
                pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def answer_of(entry):
    response = entry["response"]
    if response is None:
        return "none"
    if "held_s" in entry:
        return "late"
    return str(response["error"]["code"]) if "error" in response else response["result"].get("decision", "hello")


def wire_of(log):
    return " ".join(f"{'Q' if e['request']['method'] == REQ else 'R'}:{answer_of(e)}"
                    for e in log if e["request"]["method"] in (REQ, RES))


def run_agent(spec, env):
    done = subprocess.run([sys.executable, str(HERE / "agent.py"), json.dumps(spec)], env=env,
                          capture_output=True, text=True, timeout=60)
    audit = [json.loads(line[line.index("{"):]) for line in done.stderr.splitlines() if "ACS_AUDIT" in line]
    return done, audit


def run_once(name, rep):
    _, options, effects, statuses, wire = SCENARIOS[name]
    work = WORK / name / str(rep)
    work.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ACS_", "LAB_", "LANG"))}
    env |= {"ACS_HMAC_SECRET": SECRET, "ACS_HMAC_KEY_ID": "lab",
            "ACS_GUARDIAN_STATE_DIR": str(WORK / "guardian"), "ACS_HANDSHAKE_CACHE": str(work / "handshake"),
            "ACS_SESSION_STATE_DIR": str(work / "session")}
    own = any(k in options for k in ("kill_guardian", "outage_first", "outage_on_resume"))
    guardian = Guardian(env | options.get("guardian_env", {})) if own else shared_guardian(options, env)
    log, audit = [], []
    proxy = start_proxy(guardian, options, log)
    env |= options.get("agent_env", {}) | {"ACS_GUARDIAN_URL": f"http://127.0.0.1:{proxy.server_address[1]}/acs"}
    spec = {"thread": f"{name}-{rep}", "dir": str(work), "refunds": options.get("refunds", [A]), "message": "refund",
            "shell": bool(options.get("reference")),
            **{k: options[k] for k in ("crash", "lose_reply", "request_ids", "one_task") if k in options}}
    try:
        if options.get("outage_first"):
            guardian.kill()
            run_agent(spec, env)
            guardian.start()
            audit.append({"note": "Guardian is up again"})
        done, events = run_agent(spec, env)
        audit += events
        if options.get("crash"):
            assert done.returncode == -signal.SIGKILL, f"agent was not killed: {done.stderr[-800:]}"
            if options.get("outage_on_resume"):
                guardian.kill()
            done, events = run_agent({**spec, "crash": None, "message": None}, env)
            audit += events
        assert done.returncode == 0, done.stderr[-1500:]
    finally:
        proxy.shutdown()
        proxy.server_close()
        if own and guardian.process.poll() is None:
            guardian.kill()
    messages = json.loads(done.stdout)
    ledger = work / "provider.jsonl"
    ran = [json.loads(line) for line in ledger.read_text().splitlines()] if ledger.exists() else []
    result = {"scenario": name, "rep": rep, "provider_ledger": ran, "wire": wire_of(log),
              "sessions": len({e["request"]["params"]["metadata"]["session_id"] for e in log}),
              "handshakes": sum(e["request"]["method"] == "handshake/hello" for e in log),
              "tool_messages": [m for m in messages if m["type"] == "tool"],
              "checkpointed_args": [m["tool_calls"] for m in messages if m["tool_calls"]],
              "audit": audit, "envelopes": log}
    # Parallel calls may reach the wire in either order, so compare those scenarios as sets of entries.
    order = sorted if len(spec["refunds"]) > 1 else list
    result["as_expected"] = (sorted(e["amount"] for e in ran) == effects
                             and [m["status"] for m in result["tool_messages"]] == statuses
                             and order(result["wire"].split()) == order(wire.split()))
    return result


def guardian_view(result):
    """Every tool envelope the Guardian received, whole, minus what is new in each one and which session it is in."""
    seen = []
    for entry in result["envelopes"]:
        request = json.loads(json.dumps(entry["request"]))
        if request["method"] in (REQ, RES):
            params = request["params"]
            for new in request, params, params["payload"], params["metadata"]:
                for key in "id", "request_id", "timestamp", "signature", "request_id_ref", "session_id":
                    new.pop(key, None)
            seen.append((json.dumps(request, sort_keys=True), answer_of(entry)))
    return seen


def repeat_after_success(result):
    """True when pay_A was allowed again after the Guardian had accepted a success result for pay_A's first request."""
    first, reported = None, False
    for entry in result["envelopes"]:
        method, params = entry["request"]["method"], entry["request"]["params"]
        if method == REQ and "pay_A" in json.dumps(params["payload"]["arguments"]):
            if reported:
                return answer_of(entry) == "allow"
            first = params["request_id"]
        if method == RES and params["payload"].get("request_id_ref") == first:
            reported = params["payload"]["exit_status"] == "success" and answer_of(entry) == "allow"
    return False


def findings(runs):
    by_name = {}
    for name, result in runs:
        by_name.setdefault(name, []).append(result)
    checks = []
    for prefix, guardian in ("", "example"), ("ref_", "reference"):
        for rule in "crash", "derived", "retry":
            before, after = f"{prefix}{rule}_before_tool", f"{prefix}{rule}_after_tool"
            if {before, after} <= by_name.keys():
                views = [guardian_view(r) for n in (before, after) for r in by_name[n]]
                checks.append((f"The {guardian} Guardian receives the same tool envelopes in {before} and {after}, "
                               "ids and timestamps aside", all(v == views[0] for v in views)))
        second = prefix + "one_task_second_call"
        if second in by_name:
            checks.append((f"In {second}, pay_A is allowed again after its success result was accepted",
                           all(repeat_after_success(r) for r in by_name[second])))
        replayed = [n for n in (f"{prefix}derived_before_tool", f"{prefix}derived_after_tool") if n in by_name]
        if replayed:
            said = {m["content"] for n in replayed for r in by_name[n] for m in r["tool_messages"]}
            checks.append((f"After -32005 in {' and '.join(replayed)}, the agent is told the outcome is unknown, "
                           "never that the tool did not run",
                           all("outcome is unknown" in text and "did not run" not in text for text in said)))
    invalid = by_name.get("invalid_args")
    if invalid:
        checks.append(("In invalid_args, where the tool never ran, the Guardian is told it failed",
                       all(e["request"]["params"]["payload"]["exit_status"] == "failure"
                           for r in invalid for e in r["envelopes"] if e["request"]["method"] == RES)))
    outage = by_name.get("crash_after_tool_outage")
    if outage:
        checks.append(("In crash_after_tool_outage, where the refund ran, the agent is never told that the tool did not run",
                       all("the tool did not run" not in m["content"] for r in outage for m in r["tool_messages"])))
    checks.append(("Every run is one ACS session with one handshake, agent restarts included",
                   all(r["sessions"] == r["handshakes"] == 1 for _, r in runs)))
    return checks


def main():
    started = time.time()
    names = [n for n in SCENARIOS if not ONLY or n in ONLY]
    shutil.rmtree(WORK, ignore_errors=True)
    try:
        with ThreadPoolExecutor(4) as pool:
            jobs = [(n, pool.submit(run_once, n, r)) for r in range(REPS) for n in names]
            runs = [(n, job.result()) for n, job in jobs]
    finally:
        for guardian in shared.values():
            guardian.kill()
    out = WORK / "results" if ONLY else RESULTS  # a partial run never replaces the full results
    if not ONLY:
        shutil.rmtree(RESULTS, ignore_errors=True)
    out.mkdir(exist_ok=True)
    rows = ["| scenario | what happens | refunds that ran | tool calls on the wire | as expected |", "|---|---|---|---|---|"]
    failed = 0
    for name in names:
        mine = [r for n, r in runs if n == name]
        (out / f"{name}.json").write_text(json.dumps(mine, indent=1).replace(str(HERE), "."))
        good = sum(r["as_expected"] for r in mine)
        failed += good != len(mine)
        ran = " or ".join(sorted({", ".join(sorted(f"{e['payment_id']} {e['amount']}" for e in r["provider_ledger"])) or "none"
                                  for r in mine}))
        wires = " or ".join(sorted({r["wire"] or "nothing sent" for r in mine}))
        rows.append(f"| `{name}` | {SCENARIOS[name][0]} | {ran} | {wires} | {good}/{len(mine)} |")
    table = "\n".join(rows) + "\n"
    (out / "table.md").write_text(table)
    print(table)
    checks = findings(runs)
    for text, holds in checks:
        print(f"[{'ok' if holds else 'FAILED'}] {text}")
    failed += sum(not holds for _, holds in checks)
    print(f"{len(runs)} runs in {time.time() - started:.0f} s, {failed} scenarios or checks failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
