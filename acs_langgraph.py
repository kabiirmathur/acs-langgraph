"""Puts an ACS Guardian in front of a LangGraph ToolNode, through ToolNode's own wrap_tool_call hook.

Everything on the wire (handshake, envelope, HMAC, timeout, fail posture, audit lines) is acs.client from
ACS release 0.1.6, unchanged. This file only maps LangGraph's tool call onto two ACS steps and back.
It covers sessionStart, toolCallRequest and toolCallResult, so it is a test shim, not an ACS-Core adapter.
"""
import json
import os
import uuid

from acs.client import Config, Negotiated, Resolution, audit_event, open_session, round_trip
from acs.core import method_evaluated, modify_composition_violation, normalize_decision, request_envelope
from langchain_core.messages import ToolMessage

NAMESPACE = uuid.UUID("6f0f6b0e-6f3a-4a57-9f0e-0d5f6f1c0a11")
METHODS = ["steps/sessionStart", "steps/toolCallRequest", "steps/toolCallResult"]


class AcsGate:
    def __init__(self, thread_id, request_ids="random", on_point=lambda name, call: None):
        """request_ids is modelled on how ACS's shipped adapters number a toolCallRequest (at bcefa01):

        "random"         a uuid4 per invocation, as nat/adapter.py does
        "derived"        a uuid5 of the host's call id, as claude_code/adapter.py does
        "derived_retry"  the same, and one retry with a random id after REPLAY_DETECTED, as the TypeScript
                         shim's govern-step.ts does (Specification 17.1's recovery)
        """
        self.config = Config.from_env(os.environ)
        # ACS wants a UUID. Deriving it from the thread id keeps one ACS session across agent restarts.
        self.session_id = str(uuid.uuid5(NAMESPACE, thread_id))
        self.metadata = {"agent_id": "langgraph:refund-agent", "session_id": self.session_id,
                         "platform": "langgraph"}
        self.request_ids = request_ids
        self.on_point = on_point  # lets the experiment kill the process at an exact point

    def wrap_tool_call(self, request, execute):
        call = request.tool_call
        session = open_session(config=self.config, session_id=self.session_id, agent_id=self.metadata["agent_id"],
                               platform="langgraph", methods_implemented=METHODS, start=self._session_start)
        gated = self.config.gate(session, "steps/toolCallRequest")
        if gated is not None and not gated.proceed:
            self._audit(gated, "steps/toolCallRequest")
            return self._blocked(call, f"{gated.label} ({gated.cause})")
        if not isinstance(session, Negotiated):
            return execute(request)
        posture = self.config.posture.negotiated(session.server_hello)

        payload = {"tool": {"name": call["name"]}, "arguments": {k: {"value": v} for k, v in call["args"].items()}}
        request_id = (str(uuid.uuid4()) if self.request_ids == "random"
                      else str(uuid.uuid5(NAMESPACE, f"{self.session_id}/{call['id']}")))
        answer = self._send("steps/toolCallRequest", payload, posture, request_id)
        if (self.request_ids == "derived_retry" and isinstance(answer, Resolution)
                and answer.cause == "replay_detected_response"):
            retry_id = str(uuid.uuid4())
            retried = self._send("steps/toolCallRequest", payload, posture, retry_id)
            if not isinstance(retried, Resolution):  # only a decision replaces the refusal, as in govern-step.ts
                answer, request_id = retried, retry_id  # the result has to name the request that was decided
        if isinstance(answer, Resolution):
            self._audit(answer, "steps/toolCallRequest")
            if not answer.proceed and answer.cause == "replay_detected_response":
                # -32005 only says this request_id was seen before. The attempt it belonged to may have run the tool.
                return ToolMessage("[ACS] Not run now: the Guardian has already seen this request. An earlier attempt may "
                                   "have run the tool, so the outcome is unknown. Check it before trying again. "
                                   f"({answer.cause})", name=call["name"], tool_call_id=call["id"], status="error")
            if not answer.proceed:
                return self._blocked(call, f"{answer.label} ({answer.cause})")
        else:
            decision = normalize_decision(answer.response.get("result"))
            if decision.disposition == "modify":
                changes = decision.modifications
                overrides = changes.get("parameter_overrides")
                if modify_composition_violation(changes) or set(changes) != {"parameter_overrides"} or not overrides:
                    audit_event("modify_unsupported", session_id=self.session_id, reason_codes=["modify_unsupported"])
                    return self._blocked(call, "modify_unsupported")
                request = request.override(tool_call={**call, "args": {**call["args"], **overrides}})
            elif decision.disposition != "allow":
                # ask and defer block too: this shim has no approver.
                return self._blocked(call, f"{decision.disposition or 'unusable decision'}: {decision.reasoning}")

        self.on_point("allowed", call)
        try:
            message = execute(request)
        except Exception as error:
            self._result(call, request_id, "failure", repr(error), posture)
            raise
        self.on_point("ran", call)
        withheld = self._result(call, request_id, "failure" if message.status == "error" else "success",
                                message.content, posture)
        self.on_point("reported", call)
        if withheld:
            return ToolMessage(f"[ACS] The tool ran, but its result was withheld: {withheld}",
                               name=call["name"], tool_call_id=call["id"], status="error")
        return message

    def _session_start(self, negotiated):
        if not method_evaluated(negotiated.server_hello, "steps/sessionStart"):
            return None
        return self._send("steps/sessionStart", {}, self.config.posture.negotiated(negotiated.server_hello))

    def _result(self, call, request_id, exit_status, output, posture):
        """Report the result. Returns why it must be withheld from the model, or None."""
        answer = self._send("steps/toolCallResult", {
            "tool": {"name": call["name"]}, "exit_status": exit_status,
            "outputs": [{"value": output}], "request_id_ref": request_id}, posture)
        if isinstance(answer, Resolution):
            self._audit(answer, "steps/toolCallResult")
            return None if answer.proceed else f"{answer.label} ({answer.cause})"
        decision = normalize_decision(answer.response.get("result"))
        return None if decision.disposition == "allow" else f"{decision.disposition}: {decision.reasoning}"

    def _send(self, method, payload, posture, request_id=None):
        envelope = request_envelope(method, request_id=request_id or str(uuid.uuid4()),
                                    metadata=self.metadata, payload=json.loads(json.dumps(payload)))
        return round_trip(envelope, guardian_url=self.config.guardian_url, posture=posture,
                          session_id=self.session_id, gate=method == "steps/toolCallRequest")

    def _audit(self, resolution, method):
        audit_event(resolution.audit_type, **{**resolution.fields, "cause": resolution.cause,
                                              "session_id": self.session_id, "method": method})

    @staticmethod
    def _blocked(call, reason):
        # This hook can't see whether the call was tried before a crash or a retry, so it speaks for this attempt only.
        return ToolMessage(f"[ACS] Blocked, this attempt did not run the tool: {reason}. If the call was tried before, "
                           "that attempt may have run it, so check before trying again.",
                           name=call["name"], tool_call_id=call["id"], status="error")
