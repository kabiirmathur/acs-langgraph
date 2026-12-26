"""The ACS 0.1.6 example Guardian with a refund policy in evaluate_step, the place its README says to put one.

Signing, replay protection, the chain and the answers are the shipped code.
"""
import os
import sys
import time

from acs.guardian import example_guardian as shipped

shipped_policy = shipped.evaluate_step


def evaluate_step(method, params, request_id, chain_hash):
    base = {"type": "final", "acs_version": shipped.ACS_VERSION, "request_id": request_id, "chain_hash": chain_hash}
    payload = params.get("payload", {})
    if method == "steps/toolCallRequest":
        time.sleep(float(os.environ.get("LAB_SLOW_S", 0)))
        amount = payload["arguments"].get("amount", {}).get("value", 0)
        if amount > 1000:
            return {**base, "decision": "deny", "reasoning": "refund over 1000", "reason_codes": ["refund_limit"]}
        if amount > 100:
            return {**base, "decision": "modify", "reasoning": "refunds are capped at 100",
                    "modifications": {"parameter_overrides": {"amount": 100}}}
    return shipped_policy(method, params, request_id, chain_hash)


shipped.evaluate_step = evaluate_step
if __name__ == "__main__":
    sys.exit(shipped.main())
