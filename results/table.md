| scenario | what happens | refunds that ran | tool calls on the wire | as expected |
|---|---|---|---|---|
| `allow` | allow | pay_A 40 | Q:allow R:allow | 5/5 |
| `deny` | deny | none | Q:deny | 5/5 |
| `modify` | modify, amount 500 to 100 | pay_A 100 | Q:modify R:allow | 5/5 |
| `timeout_default` | answer held past the 5 s limit, default posture | none | Q:late | 5/5 |
| `timeout_agent_open` | same, agent opts into proceed, Guardian says deny | none | Q:late | 5/5 |
| `timeout_both_open` | same, agent and Guardian both say proceed | pay_A 40 | Q:late R:allow | 5/5 |
| `guardian_dies_deciding` | Guardian killed while deciding | none | Q:none | 5/5 |
| `guardian_dies_after_allow` | Guardian killed after allow, while the tool runs | pay_A 40 | Q:allow R:none | 5/5 |
| `guardian_down_at_start` | Guardian down for the first message, up for the second | none | nothing sent | 5/5 |
| `crash_checkpointed` | agent killed after the tool step was checkpointed | pay_A 40 | Q:allow R:allow | 5/5 |
| `crash_before_tool` | agent killed after allow, before the tool ran | pay_A 40 | Q:allow Q:allow R:allow | 5/5 |
| `crash_after_tool` | agent killed after the tool ran, before the result was sent | pay_A 40, pay_A 40 | Q:allow Q:allow R:allow | 5/5 |
| `crash_second_call` | two calls in one turn, agent killed in the second after the first was reported | pay_A 40, pay_A 40, pay_B 60 | Q:allow Q:allow R:allow Q:allow Q:allow R:allow R:allow | 5/5 |
| `reply_lost_retry` | no crash: provider reply lost, LangGraph's default RetryPolicy | pay_A 40, pay_A 40 | Q:allow R:allow Q:allow R:allow | 5/5 |
| `stable_id_after_tool` | crash_after_tool, request_id derived from the call id | pay_A 40 | Q:allow Q:-32005 | 5/5 |
| `stable_id_before_tool` | crash_before_tool, request_id derived from the call id | none | Q:allow Q:-32005 | 5/5 |
| `key_second_call` | crash_second_call with a call key on the wire | pay_A 40 | Q:allow Q:allow R:allow Q:deny Q:deny | 5/5 |
| `key_after_tool` | crash_after_tool with a call key on the wire | pay_A 40 | Q:allow Q:deny | 5/5 |
| `key_two_real` | control: two genuine refunds with equal arguments and a call key | pay_A 40, pay_A 40 | Q:allow Q:allow R:allow R:allow or Q:allow R:allow Q:allow R:allow | 5/5 |
