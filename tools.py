"""
Step 2: The analysis tools the agent will choose between.

  Tool 1: run_sql(query)
      Runs a read-only SELECT query against loans.db (either table, joins too).
      Good for counts, filters, and specific lookups.
      Example question: "How many loans are overdue?"

  Tool 2: summarize_by(group_by, metric, stat, include_paid_off)
      Uses pandas to group the loans by one column and calculate
      a statistic (avg, sum, count, min, max) on another column.
      Example question: "Which region has the highest average balance?"

  Tool 3: loans_without_recent_payment(days, status)
      JOINS the loans and payments tables to find active loans with no
      payment in the last N days (including loans that never paid at all).
      Example question: "Which overdue loans haven't paid in 90 days?"

All tools return plain Python data (lists/dicts), which the AI model
will later read and explain in ordinary English.
"""

import sqlite3
from datetime import date, timedelta

import pandas as pd

DB_PATH = "loans.db"
AS_OF = date(2026, 11, 5)  # the same fixed "as of" date the generator uses

# Columns the summary tool is allowed to use (keeps the agent from asking for nonsense)
GROUP_COLUMNS = ["borrower_region", "status"]
METRIC_COLUMNS = ["current_balance", "original_amount", "interest_rate", "days_past_due"]
STATS = ["avg", "sum", "count", "min", "max"]


# ---------------------------------------------------------------------------
# Tool 1: SQL
# ---------------------------------------------------------------------------
def run_sql(query: str) -> dict:
    """Run a read-only SELECT query and return the column names and rows."""
    cleaned = query.strip().rstrip(";")

    # Guardrail 1: only SELECT statements, and only one statement
    if not cleaned.lower().startswith("select"):
        return {"error": "Only SELECT queries are allowed."}
    if ";" in cleaned:
        return {"error": "Only one query at a time is allowed."}

    try:
        # Guardrail 2: open the database in read-only mode
        with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
            cursor = conn.execute(cleaned)
            columns = [c[0] for c in cursor.description]
            rows = cursor.fetchmany(50)  # Guardrail 3: cap the size of the result
        return {"columns": columns, "rows": [list(r) for r in rows]}
    except sqlite3.Error as e:
        return {"error": f"SQL error: {e}"}


# ---------------------------------------------------------------------------
# Tool 2: Python / pandas summary
# ---------------------------------------------------------------------------
def summarize_by(group_by: str, metric: str, stat: str = "avg",
                 include_paid_off: bool = False) -> dict:
    """Group loans by one column and compute a statistic on another."""
    if group_by not in GROUP_COLUMNS:
        return {"error": f"group_by must be one of {GROUP_COLUMNS}"}
    if metric not in METRIC_COLUMNS:
        return {"error": f"metric must be one of {METRIC_COLUMNS}"}
    if stat not in STATS:
        return {"error": f"stat must be one of {STATS}"}

    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
        df = pd.read_sql("SELECT * FROM loans", conn)

    # Paid-off loans have a $0 balance, which would drag averages down,
    # so they are left out unless asked for.
    if not include_paid_off:
        df = df[df["status"] != "Paid Off"]

    pandas_stat = "mean" if stat == "avg" else stat
    result = (df.groupby(group_by)[metric]
                .agg(pandas_stat)
                .round(2)
                .sort_values(ascending=False))

    return {
        "group_by": group_by,
        "metric": metric,
        "stat": stat,
        "include_paid_off": include_paid_off,
        "results": [{group_by: k, f"{stat}_{metric}": v} for k, v in result.items()],
    }


# ---------------------------------------------------------------------------
# Tool 3: the JOIN — loans + payments
# ---------------------------------------------------------------------------
ACTIVITY_STATUSES = ["Current", "Overdue", "any"]


def loans_without_recent_payment(days, status: str = "any") -> dict:
    """Join loans to payments and find active loans whose most recent payment
    is more than `days` days old -- including loans that never paid at all.
    Paid-off loans are excluded: they owe nothing, so they can't be 'behind'."""
    # Guardrail 1: days must be a sensible whole number
    try:
        days = int(days)
    except (TypeError, ValueError):
        return {"error": "days must be a whole number between 1 and 3650"}
    if not 1 <= days <= 3650:
        return {"error": "days must be a whole number between 1 and 3650"}

    # Guardrail 2: status comes from a fixed allowlist
    if status not in ACTIVITY_STATUSES:
        return {"error": f"status must be one of {ACTIVITY_STATUSES}"}

    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as conn:
        loans_df = pd.read_sql("SELECT * FROM loans", conn)
        last_pay = pd.read_sql(
            "SELECT loan_id, MAX(payment_date) AS last_payment_date "
            "FROM payments GROUP BY loan_id", conn)

    # The join: every loan, with its most recent payment date (if any)
    df = loans_df.merge(last_pay, on="loan_id", how="left")
    df = df[df["status"] != "Paid Off"]
    if status != "any":
        df = df[df["status"] == status]

    cutoff = (AS_OF - timedelta(days=days)).isoformat()
    stale = df[df["last_payment_date"].isna() | (df["last_payment_date"] < cutoff)]
    stale = stale.sort_values("current_balance", ascending=False)

    return {
        "days": days,
        "status": status,
        "as_of": AS_OF.isoformat(),
        "count": int(len(stale)),
        "total_balance_owed": round(float(stale["current_balance"].sum()), 2),
        # Guardrail 3: cap the listing at 50 rows, like run_sql
        "loans": (stale[["loan_id", "borrower_region", "current_balance",
                         "days_past_due", "last_payment_date"]]
                  .head(50).fillna("never").to_dict("records")),
    }
