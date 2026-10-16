# AnalystAgent

Multi-agent text-to-insight system over a SQL warehouse. A **planner** scopes the analysis, an **executor**
writes SQL grounded in the live schema and business definitions, and a **critic** checks the result before
anything is reported. Successful execution is not treated as correctness.

```
question -> Planner -> Executor -> run_query (read-only) -> Critic -> (revise | accept) -> Insight
                          ^                                    |
                          +---------- feedback loop -----------+   (max 4 attempts)
```

## Design

- **Schema grounding** (`schema.py`): tables, types, foreign keys, and the allowed values of low-cardinality
  columns are introspected from the database and put in every prompt, together with a business glossary
  (revenue counts completed orders only, discounts are per order, and so on).
- **Safe execution** (`sql_guard.py`): read-only connection, SQLite authorizer that denies everything but
  SELECT, single statement only, row cap, and a time limit.
- **Self-correction** (`agents.py`): execution errors are fed back to the executor verbatim.
- **Critic** (`lint.py` + LLM review): deterministic rules catch queries that run but are wrong
  (missing business-rule filter, `COUNT(order_id)` after a line-item join, summing a per-order discount per
  line, payment/item fan-out, empty or all-NULL results, top-N row count). If the rules pass, an LLM reviews
  the SQL and a result preview against the question. If concerns remain after the last attempt, the answer
  is returned flagged `verified=False` with the open issues as caveats.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # only pytest; the Ollama client is stdlib
ollama pull qwen2.5:7b                  # runs fully local; override with OLLAMA_MODEL / OLLAMA_HOST
.venv/bin/python -m analyst_agent.cli --build
.venv/bin/python -m analyst_agent.cli "Which are the top 5 products by revenue?"
.venv/bin/python -m pytest              # no model needed
```

## Evaluation

`evals/benchmark.py` defines 100 questions with gold SQL over the synthetic warehouse; 72 are marked
`trap` (a natural query executes but returns the wrong number). Scoring is execution accuracy: the
predicted result set must equal the gold result set. Wrong answers are bucketed into failure modes
(`missing_business_rule`, `wrong_row_count`, `wrong_values`, ...).

```bash
.venv/bin/python -m evals.run_eval --dry-run      # harness check (gold vs gold), no API calls
.venv/bin/python -m evals.run_eval                # live run against the local Ollama model
.venv/bin/python -m evals.run_eval --no-critic    # ablation without the LLM critic
```

No live results are recorded in this repo yet. Run the eval and report the numbers it prints; do not
quote the dry-run, which only proves the harness works.
