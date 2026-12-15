"""Generate a small FICTIONAL mortgage-loan database and save it to loans.db.

Two tables:
  loans    - 200 fictional mortgages
  payments - the payments received on those loans (joins to loans on loan_id)
"""

import random
import sqlite3
from datetime import date, timedelta

import pandas as pd

random.seed(42)  # same data every run
REGIONS = ["Boston Metro", "Central MA", "Western MA", "North Shore", "South Shore", "Cape & Islands"]
TODAY = date(2026, 11, 5)  # fixed "as of" date, so the data never shifts over time

loans = []
payments = []


def add_payment(loan_id, days_ago, amount):
    payments.append({
        "payment_id": f"PM{len(payments) + 1:04d}",
        "loan_id": loan_id,
        "payment_date": (TODAY - timedelta(days=days_ago)).isoformat(),
        "amount": amount,
    })


for i in range(1, 201):
    loan_id = f"LN{i:04d}"
    original_amount = random.randint(150, 650) * 1000
    origination_date = TODAY - timedelta(days=random.randint(365, 365 * 15))
    years_paid = (TODAY - origination_date).days / 365
    current_balance = round(original_amount * max(0.05, 1 - years_paid * 0.04), 2)
    monthly_payment = round(original_amount * random.uniform(0.005, 0.007), 2)

    roll = random.random()
    if roll < 0.75:
        status, days_past_due = "Current", 0
    elif roll < 0.92:
        status, days_past_due = "Overdue", random.choice([30, 60, 90, 120])
    else:
        status, days_past_due, current_balance = "Paid Off", 0, 0.0

    # Payment history (what makes the payments table joinable and interesting):
    #   Current  - paid recently, and the month before that
    #   Overdue  - last payment roughly days_past_due ago;
    #              120-day loans have gone completely dark (no payments at all)
    #   Paid Off - one final payment, a long time ago
    if status == "Current":
        last = random.randint(5, 30)
        add_payment(loan_id, last, monthly_payment)
        add_payment(loan_id, last + random.randint(28, 33), monthly_payment)
    elif status == "Overdue" and days_past_due < 120:
        add_payment(loan_id, days_past_due + random.randint(1, 15), monthly_payment)
    elif status == "Paid Off":
        add_payment(loan_id, random.randint(120, 720), monthly_payment)

    loans.append({
        "loan_id": loan_id,
        "borrower_region": random.choice(REGIONS),
        "original_amount": original_amount,
        "current_balance": current_balance,
        "interest_rate": round(random.uniform(2.75, 7.5), 3),
        "origination_date": origination_date.isoformat(),
        "days_past_due": days_past_due,
        "status": status,
    })

with sqlite3.connect("loans.db") as conn:
    pd.DataFrame(loans).to_sql("loans", conn, if_exists="replace", index=False)
    pd.DataFrame(payments).to_sql("payments", conn, if_exists="replace", index=False)

print(f"Created loans.db with {len(loans)} fictional loans and {len(payments)} payments")
