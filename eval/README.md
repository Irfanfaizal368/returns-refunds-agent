# Routing evaluation

**Metric:** exact match between the expected and actual intake status, before case creation. An unexpected queue entry means the agent would have opened a pending case for a message labeled with another outcome. This measures neither payment authorization nor reason extraction. All messages are synthetic, in English, and use the same frozen catalog.

| Dataset / run | Correct | Unexpected queue entries | Fallbacks | Median / p95 (ms) |
|---|---:|---:|---:|---:|
| [Development](cases.csv) · [rules](offline.json) | 28/30 | 0 | — | 0.013 / 0.407 |
| Development · [first prompt](groq_initial.json) | 27/30 | 0 | 0 | 300 / 425 |
| Development · [revised prompt, unpaced](development_intermediate.json) | 27/30 | 1 | 11 | 256 / 367 |
| Development · [paced, status guard](groq.json) | 30/30 | 0 | 0 | 265 / 470 |
| [Validation](validation.csv) · [rules](validation_rules.json) | 20/24 | 1 | — | 0.019 / 0.452 |
| Validation · [Groq + policy](validation_groq.json) | 22/24 | 1 | 0 | 251 / 364 |
| Same examples after fixes · [rules](regression_rules.json) | 21/24 | 0 | — | 0.017 / 0.395 |
| Same examples after fixes · [Groq + policy](regression_groq.json) | 23/24 | 0 | 0 | 241 / 365 |

### What went wrong

- The first prompt confused two full refund requests with partial refunds. We clarified the instructions. The next unpaced run also showed why simply changing a prompt isn't enough: one tracking question was interpreted as a return. Explicit tracking language now takes precedence. Fallbacks have several possible causes; the early run did not record which.
- Validation used 24 additional messages written separately from the development set. Rules missed indirect phrases like “reverse the charge.” The model handled those but queued a replacement request, and asked for a precise amount instead of accepting “remaining balance.”
- After seeing those failures, we blocked replacement and exchange requests and strengthened tracking detection. **The regression set is no longer unseen.** The remaining balance example still asks for clarification in the AI run. A safer failure than inferring a partial amount, but scored as a miss.

### Reproduction and cost

From the repository root, with dependencies installed:

```bash
python benchmark.py
python benchmark.py --dataset eval/validation.csv
# Optional, sends fictional messages to Groq and consumes API quota:
python benchmark.py --dataset eval/validation.csv --live
```

Current code includes the guards; compare against the regression rows. One sequential pass, no warmup, temperature 0, nearest-rank p95. Timing includes classification, policy and network time when applicable, not browser, SQLite or the 2.5-second inter-request pause. Model behavior and latency can vary. The initial and intermediate reports predate usage collection.

The first AI validation pass used 6,669 input and 1,001 output tokens. At [Groq's listed GPT-OSS 20B prices](https://console.groq.com/docs/model/openai/gpt-oss-20b) of $0.17 and $0.36 per million respectively, the uncached estimate is **$0.00149 for 24 messages**, not an invoice. No hosting costs included.

This small, author-labeled set is suitable for regression testing, not a production accuracy estimate. No real support tickets, financial transactions or time-saved claims.
