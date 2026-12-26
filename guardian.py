"""The ACS 0.1.6 example Guardian with a refund policy in evaluate_step, the place its README says to put one.

Signing, replay protection, the chain and the answers are the shipped code. LAB_EFFECT_KEY=1 adds the extra rule
that the last experiments use: remember each effect key and refuse a second call with the same one.
"""
import os
import sys
import threading
import time

from acs.guardian import example_guardian as shipped

shipped_policy = shipped.evaluate_step
effects, lock = {}, threading.Lock()  # effect key -> "allowed" | "success" | "failure"
requests = {}  # request_id -> effect key


def evaluate_step(method, params, request_id, chain_hash):
    base = {"type": "final", "acs_version": shipped.ACS_VERSION, "request_id": request_id, "chain_hash": chain_hash}
    payload = params.get("payload", {})
    if method == "steps/toolCallRequest":
        time.sleep(float(os.environ.get("LAB_SLOW_S", 0)))
        amount = payload["arguments"].get("amount", {}).get("value", 0)
        if amount > 1000:
            return {**base, "decision": "deny", "reasoning": "refund over 1000", "reason_codes": ["refund_limit"]}
        key = payload.get("x_effect_key")
        if os.environ.get("LAB_EFFECT_KEY") and key:
            key = (params["metadata"]["session_id"], key)
            with lock:
                before = effects.get(key)
                if before is None:
                    effects[key] = "allowed"
                    requests[request_id] = key
            if before == "success":
                return {**base, "decision": "deny", "reasoning": "this call already succeeded",
                        "reason_codes": ["effect_already_done"]}
            if before:
                return {**base, "decision": "deny", "reasoning": "an earlier attempt has no known outcome",
                        "reason_codes": ["effect_outcome_unknown"]}
        if amount > 100:
            return {**base, "decision": "modify", "reasoning": "refunds are capped at 100",
                    "modifications": {"parameter_overrides": {"amount": 100}}}
    if method == "steps/toolCallResult":
        key = requests.get(payload.get("request_id_ref"))
        if key:
            effects[key] = payload["exit_status"]
    return shipped_policy(method, params, request_id, chain_hash)


shipped.evaluate_step = evaluate_step
if __name__ == "__main__":
    sys.exit(shipped.main())
