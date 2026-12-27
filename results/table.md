| scenario | what happens | refunds that ran | tool calls on the wire | as expected |
|---|---|---|---|---|
| `allow` | allow | pay_A 40 | Q:allow R:allow | 5/5 |
| `deny` | deny | none | Q:deny | 5/5 |
| `modify` | modify, amount 500 to 100 | pay_A 100 | Q:modify R:allow | 5/5 |
| `invalid_args` | allow, then the tool refuses the arguments: payment_id is a number | none | Q:allow R:allow | 5/5 |
| `timeout_default` | answer held past the 5 s limit, default posture | none | Q:late | 5/5 |
| `timeout_agent_open` | same, agent opts into proceed, Guardian says deny | none | Q:late | 5/5 |
| `timeout_both_open` | same, agent and Guardian both say proceed | pay_A 40 | Q:late R:allow | 5/5 |
| `guardian_dies_deciding` | Guardian killed while deciding | none | Q:none | 5/5 |
| `guardian_dies_after_allow` | Guardian killed after allow, while the tool runs | pay_A 40 | Q:allow R:none | 5/5 |
| `guardian_down_at_start` | Guardian down for the first message, up for the second | none | nothing sent | 5/5 |
| `crash_checkpointed` | agent killed after the tool step was checkpointed | pay_A 40 | Q:allow R:allow | 5/5 |
| `crash_before_tool` | agent killed after allow, before the tool ran | pay_A 40 | Q:allow Q:allow R:allow | 5/5 |
| `crash_after_tool` | agent killed after the tool ran, before the result was sent | pay_A 40, pay_A 40 | Q:allow Q:allow R:allow | 5/5 |
| `crash_second_call` | two calls in one turn, agent killed in the second after the first was reported | pay_A 40, pay_B 60 | Q:allow Q:allow R:allow Q:allow R:allow | 5/5 |
| `one_task_second_call` | crash_second_call with both calls in one LangGraph task (not the prebuilt default) | pay_A 40, pay_A 40, pay_B 60 | Q:allow Q:allow R:allow Q:allow Q:allow R:allow R:allow | 5/5 |
| `crash_after_tool_outage` | agent killed after the tool ran, Guardian down when the thread is resumed | pay_A 40 | Q:allow Q:none | 5/5 |
| `reply_lost_retry` | no crash: provider reply lost, tool node has a RetryPolicy() | pay_A 40, pay_A 40 | Q:allow R:allow Q:allow R:allow | 5/5 |
| `derived_before_tool` | crash_before_tool, request_id derived from the call id | none | Q:allow Q:-32005 | 5/5 |
| `derived_after_tool` | crash_after_tool, request_id derived from the call id | pay_A 40 | Q:allow Q:-32005 | 5/5 |
| `retry_before_tool` | crash_before_tool, derived request_id, one retry with a random one after -32005 | pay_A 40 | Q:allow Q:-32005 Q:allow R:allow | 5/5 |
| `retry_after_tool` | crash_after_tool, derived request_id, one retry with a random one after -32005 | pay_A 40, pay_A 40 | Q:allow Q:-32005 Q:allow R:allow | 5/5 |
| `ref_allow` | reference Guardian: allow | pay_A 40 | Q:allow R:allow | 5/5 |
| `ref_deny` | reference Guardian: stock policy denies `rm -rf /` | none | Q:deny | 5/5 |
| `ref_timeout` | reference Guardian: answer held past 5 s; it declares proceed, the agent doesn't opt in | none | Q:late | 5/5 |
| `ref_crash_checkpointed` | reference Guardian: agent killed after the tool step was checkpointed | pay_A 40 | Q:allow R:allow | 5/5 |
| `ref_crash_before_tool` | reference Guardian: agent killed after allow, before the tool ran | pay_A 40 | Q:allow Q:allow R:allow | 5/5 |
| `ref_crash_after_tool` | reference Guardian: agent killed after the tool ran, before the result was sent | pay_A 40, pay_A 40 | Q:allow Q:allow R:allow | 5/5 |
| `ref_crash_second_call` | reference Guardian: two calls in one turn, agent killed in the second after the first was reported | pay_A 40, pay_B 60 | Q:allow Q:allow R:allow Q:allow R:allow | 5/5 |
| `ref_one_task_second_call` | reference Guardian: crash_second_call with both calls in one LangGraph task (not the prebuilt default) | pay_A 40, pay_A 40, pay_B 60 | Q:allow Q:allow R:allow Q:allow Q:allow R:allow R:allow | 5/5 |
| `ref_reply_lost_retry` | reference Guardian: no crash: provider reply lost, tool node has a RetryPolicy() | pay_A 40, pay_A 40 | Q:allow R:allow Q:allow R:allow | 5/5 |
| `ref_derived_before_tool` | reference Guardian: crash_before_tool, request_id derived from the call id | none | Q:allow Q:-32005 | 5/5 |
| `ref_derived_after_tool` | reference Guardian: crash_after_tool, request_id derived from the call id | pay_A 40 | Q:allow Q:-32005 | 5/5 |
| `ref_retry_before_tool` | reference Guardian: crash_before_tool, derived request_id, one retry with a random one after -32005 | pay_A 40 | Q:allow Q:-32005 Q:allow R:allow | 5/5 |
| `ref_retry_after_tool` | reference Guardian: crash_after_tool, derived request_id, one retry with a random one after -32005 | pay_A 40, pay_A 40 | Q:allow Q:-32005 Q:allow R:allow | 5/5 |
