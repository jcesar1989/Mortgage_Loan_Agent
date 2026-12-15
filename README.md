# Mortgage Loan Agent

> **Deliverables:** [`Mortgage_Loan_Agent_Demo.pptx`](Mortgage_Loan_Agent_Demo.pptx) (class presentation) · [`Mortgage_Loan_Agent_V1_vs_V2.pptx`](Mortgage_Loan_Agent_V1_vs_V2.pptx) (final version comparison) · [`Mortgage_Loan_Agent_Project_Document.pdf`](Mortgage_Loan_Agent_Project_Document.pdf) (project document)

A small AI agent that answers plain-English questions about a fictional mortgage-loan portfolio. A local Llama model (running through [Ollama](https://ollama.com)) reads your question, decides which of three analysis tools to call — or asks a clarifying question if yours is ambiguous — runs it against a two-table SQLite database, and explains the result in ordinary English.

Everything runs locally — no API keys, no cloud services, and all loan data is fictional.

## How it works

```
Your question
     │
     ▼
 agent.py ──► Llama 3.1 (via Ollama) decides what to do
     │
     ├──► run_sql(query)                      — read-only SELECT (joins allowed)
     ├──► summarize_by(...)                   — pandas group-by statistics
     ├──► loans_without_recent_payment(...)   — JOINs loans + payments
     └──► clarify(question)                   — asks YOU a question if yours is ambiguous
     │
     ▼
 Llama explains the tool result in 1–2 plain-English sentences
```

## Project files

| File | Purpose |
|---|---|
| `generate_loans.py` | Step 1 — creates `loans.db` with 200 fictional loans and their payment history (seeded, so the data is the same every run) |
| `tools.py` | Step 2 — the three analysis tools the agent chooses between |
| `agent.py` | Step 3 — the agent loop: question → decision → tool call → plain-English answer |
| `tests.py` | Step 4 — tests that verify answers against the database and prove problem cases fail safely |
| `loans.db` | The generated SQLite database (tables `loans` and `payments`) |
| `requirements.txt` | Python dependencies |

## Setup (one time)

1. Install [Ollama](https://ollama.com) and pull the model:

   ```
   ollama pull llama3.1
   ```

2. Install the Python dependencies:

   ```
   python -m pip install -r requirements.txt
   ```

3. Generate the database:

   ```
   python generate_loans.py
   ```

## Usage

Ask a question as a command-line argument:

```
python agent.py "How many loans are overdue?"
python agent.py "Which region has the highest average balance?"
python agent.py "Which overdue loans have made no payment in the last 90 days?"
```

Run with no arguments to use the default question ("How many loans are overdue?").

The output shows each step so you can see what the agent did:

```
[Question] How many loans are overdue?

[Tool call] run_sql({"query": "SELECT COUNT(*) FROM loans WHERE status = 'Overdue'"})
[Tool result] {"columns": ["COUNT(*)"], "rows": [[42]]}

[Answer] There are 42 loans that are overdue.
```

If the question is ambiguous, the agent asks instead of guessing:

```
[Question] Which loans are behind on their payments?

[Tool call] clarify({"question": "Do you mean loans whose status is Overdue,
            or loans with no recent payment in the payments table?"})
```

## The data

The `loans` table has 200 fictional mortgages:

| Column | Type | Notes |
|---|---|---|
| `loan_id` | text | e.g. `LN0042` |
| `borrower_region` | text | Boston Metro, Central MA, Western MA, North Shore, South Shore, Cape & Islands |
| `original_amount` | integer | $150k–$650k |
| `current_balance` | real | $0 for paid-off loans |
| `interest_rate` | real | 2.75%–7.5% |
| `origination_date` | text | YYYY-MM-DD, 1–15 years ago |
| `days_past_due` | integer | 0, 30, 60, 90, or 120 |
| `status` | text | `Current`, `Overdue`, or `Paid Off` |

The `payments` table has 338 payments received on those loans:

| Column | Type | Notes |
|---|---|---|
| `payment_id` | text | e.g. `PM0042` |
| `loan_id` | text | joins to `loans.loan_id` |
| `payment_date` | text | YYYY-MM-DD |
| `amount` | real | the payment received |

72% of loans are Current, 21% Overdue, and 7% Paid Off. Current loans paid recently; overdue loans paid roughly `days_past_due` days ago — and the 120-day loans have gone completely dark (no payments on record at all). Everything is generated from a fixed seed with a fixed as-of date (2026-11-05), so the data and every answer are reproducible.

## The tools

- **`run_sql(query)`** — runs a read-only SQLite SELECT query against either table; joins on `loan_id` are allowed. Best for counts, filters, and looking up specific loans.
- **`summarize_by(group_by, metric, stat, include_paid_off)`** — groups loans by `borrower_region` or `status` and computes a statistic (`avg`, `sum`, `count`, `min`, `max`) on a numeric column with pandas. Best for comparing groups. Paid-off loans are excluded by default so their $0 balances don't drag averages down.
- **`loans_without_recent_payment(days, status)`** — the JOIN tool: merges `loans` with each loan's most recent payment and returns the active loans with no payment in the last `days` days (including loans that never paid at all), with the count and total balance owed. Best for payment-activity questions like "which overdue loans haven't paid in 90 days?"
- **`clarify(question)`** — not an analysis tool: the model calls it when the question is ambiguous (e.g. "behind on payments" — status `Overdue`, or no recent payment?). The agent passes the clarifying question back to you instead of guessing.

## Testing

Results are never trusted just because the model says so — `tests.py` checks them against the database directly and demonstrates problem cases:

```
python tests.py           # fast: tool correctness + problem cases (no model needed)
python tests.py --agent   # also runs 5 end-to-end agent tests (needs Ollama)
```

What it covers:

- **Correctness** — tool results are compared against ground truth computed straight from `loans.db`: a direct SQL count, a group-by re-done in SQL, the paid-off exclusion verified both ways (the tool's average matches SQL *with* the filter, and including paid-off loans would change the answer), and the join tool's stale-loan count re-done as a direct SQL join.
- **Problem cases** — a `DELETE` query, chained statements (`SELECT 1; DROP TABLE loans`), a nonexistent column, an invalid group-by column, an invalid statistic, a nonsense number of days, and an off-allowlist status are all rejected with an error instead of crashing or changing data.
- **End-to-end (with `--agent`)** — the agent's answers must contain the true overdue count and the true stale-loan count; an ambiguous question is asked **three times** and must come back as a clarifying question on at least two of them (the model isn't deterministic, so reliability is tested as a rate, not a single roll); after asking the agent to *delete* data, the row count is verified unchanged (in practice the model does attempt a `DELETE` — and the read-only guardrail blocks it); and a question about data the tables don't have (average credit score) must be declined, not answered with an invented number.

All 19 tests pass; the script exits nonzero if any fail.

## Guardrails

The agent can't damage the data, run away with huge results, or bluff past a bad question:

- Only single `SELECT` statements are allowed — no inserts, updates, deletes, or chained statements.
- The database is opened in read-only mode.
- SQL results are capped at 50 rows, and the join tool caps its loan listing at 50 rows too.
- `summarize_by` only accepts columns and statistics from fixed allowlists; `loans_without_recent_payment` only accepts a sensible day range (1–3650) and statuses from a fixed allowlist.
- Ambiguity is clarified, not guessed: for a question that could mean two different things, the model is instructed to call the `clarify` tool and ask, instead of silently picking an interpretation.
- The system prompt tells the model to always use a tool and never guess numbers.
- Missing information is refused, not invented: the prompt tells the model the two tables contain nothing beyond their columns (no credit scores, names, incomes...) and to decline rather than substitute a different column, and a reminder at the explain step tells it to report tool errors plainly instead of dressing them up as answers.
