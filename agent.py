"""
Step 3: The agent. A local Llama model (via Ollama) reads a question,
picks one of the three tools, and explains the result in plain English.
If the question is ambiguous, it asks a clarifying question instead.

Setup (one time):
  1. Install Ollama from https://ollama.com
  2. In a terminal:  ollama pull llama3.1
  3. pip install ollama pandas

Run:
  python agent.py "How many loans are overdue?"
  python agent.py "Which region has the highest average balance?"
"""

import json
import sys

from ollama import chat

from tools import run_sql, summarize_by, loans_without_recent_payment

MODEL = "llama3.1"

SYSTEM_PROMPT = """You answer questions about a fictional mortgage-loan database using tools.

The SQLite database has two tables:

Table loans (200 fictional mortgages):
  loan_id (text), borrower_region (text), original_amount (integer),
  current_balance (real), interest_rate (real), origination_date (text, YYYY-MM-DD),
  days_past_due (integer), status (text: 'Current', 'Overdue', or 'Paid Off')

Table payments (payments received on those loans):
  payment_id (text), loan_id (text, joins to loans.loan_id),
  payment_date (text, YYYY-MM-DD), amount (real)

Regions: 'Boston Metro', 'Central MA', 'Western MA', 'North Shore', 'South Shore', 'Cape & Islands'

Which tool to use:
- run_sql: counts, filters, and lookups of specific loans or payments.
  It can also JOIN the two tables on loan_id.
- summarize_by: comparing groups of loans (for example, averages by region).
- loans_without_recent_payment: questions about payment INACTIVITY, for
  example "which overdue loans have not made a payment in the last 90 days".
  For ANY question about loans with no payment, a missing payment, or no
  recent payment in some number of days, you MUST use this tool -- never
  write that query yourself with run_sql.

Decide how to respond by checking these rules IN ORDER:

RULE 1 - Missing data. The database contains NOTHING else: no credit scores,
borrower names, incomes, or property values. If the question asks for
information that is not in the columns above, do NOT call a tool and do NOT
substitute a different column in its place. Reply only that the loans data
does not include that information. (Borrowers are anonymous in this data:
"who is the borrower" cannot be answered.)

RULE 2 - Read-only. The data cannot be changed. If asked to insert, update,
or delete anything, do NOT call a tool; reply that the data is read-only.

RULE 3 - Ambiguous questions. If the question could reasonably mean two
different things with different answers, do NOT pick one meaning and do NOT
query. Call the clarify tool with ONE short clarifying question instead.
Example: "which loans are behind on their payments?" is ambiguous -- it
could mean loans whose status is 'Overdue', or loans with no recent payment
in the payments table -- so for it you must call clarify, not run_sql.
Example: "how many loans are late?" is ambiguous for the same reason --
you must call clarify, not run_sql.
Any question that uses the word "behind", "late", or "delinquent" without
defining it is ambiguous in this way: always call clarify for it, never
run_sql. Write the clarifying question in plain words and do NOT put
quotation marks inside it.
Exception: if the question contains "where that means", the user has
already clarified. Never call clarify for it -- use the stated meaning and
call a query tool.

RULE 4 - Everything else: call exactly one tool and never guess numbers.
After you get the tool result, explain the answer in one or two
plain-English sentences, using only numbers that appear in the result."""

# Descriptions of the tools that the model reads to decide which one to use
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": "Run a read-only SQLite SELECT query against the loans and "
                           "payments tables (joins on loan_id are allowed).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "A single SQLite SELECT statement."}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "summarize_by",
            "description": "Group loans by a column and compute a statistic on a numeric column, sorted highest first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "group_by": {"type": "string", "enum": ["borrower_region", "status"]},
                    "metric": {"type": "string", "enum": ["current_balance", "original_amount",
                                                          "interest_rate", "days_past_due"]},
                    "stat": {"type": "string", "enum": ["avg", "sum", "count", "min", "max"]},
                },
                "required": ["group_by", "metric", "stat"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "loans_without_recent_payment",
            "description": "JOIN the loans and payments tables to find active loans "
                           "with no payment in the last N days (including loans that "
                           "never made a payment). Returns the count, the total "
                           "balance owed, and the loans themselves.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer",
                             "description": "How many days back to look, e.g. 90."},
                    "status": {"type": "string", "enum": ["Current", "Overdue", "any"],
                               "description": "Optionally limit to one loan status."},
                },
                "required": ["days"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "clarify",
            "description": "Use this when the user's question is AMBIGUOUS -- it could "
                           "reasonably mean two different things with different answers. "
                           "Pass the one short clarifying question to ask the user. "
                           "Example: 'which loans are behind on their payments?' could "
                           "mean status 'Overdue' or no recent payment, so call clarify "
                           "instead of running a query. Do not put quotation marks "
                           "inside the clarifying question.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string",
                                 "description": "The one clarifying question to ask the user."},
                },
                "required": ["question"],
            },
        },
    },
]

AVAILABLE_TOOLS = {"run_sql": run_sql, "summarize_by": summarize_by,
                   "loans_without_recent_payment": loans_without_recent_payment}


def tool_call_written_as_text(content: str):
    """The model sometimes writes a tool call as JSON text instead of a real
    tool call. Try to recover the tool name and arguments from the text."""
    start = content.find("{")
    if start == -1:
        return None
    try:
        parsed, _ = json.JSONDecoder().raw_decode(content[start:])
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or "name" not in parsed:
        return None
    args = parsed.get("parameters") or parsed.get("arguments") or {}
    return parsed["name"], args


def ask(question: str, interactive: bool = False) -> str:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]

    # The model gets up to 3 decision rounds: enough for one clarify
    # exchange with the user followed by a real tool call.
    for _round in range(3):
        # 1. Ask the model; it should respond with a tool call
        # temperature 0 makes the model's choice repeatable run to run
        response = chat(model=MODEL, messages=messages, tools=TOOLS,
                        options={"temperature": 0})
        messages.append(response.message)

        # Collect the tool calls -- real ones, or one written as plain text
        calls = [(c.function.name, c.function.arguments)
                 for c in (response.message.tool_calls or [])]
        if not calls:
            text_call = tool_call_written_as_text(response.message.content)
            if text_call is None:
                return response.message.content  # a plain-words answer
            calls = [text_call]

        # 2. Run each tool the model asked for, and hand the results back
        clarified = False
        for name, args in calls:
            print(f"\n[Tool call] {name}({json.dumps(args)})")

            # The model decided the question is ambiguous. In a terminal we
            # ask the user and keep going; otherwise (tests, scripts) we
            # return the clarifying question as the answer.
            if name == "clarify":
                q = args.get("question", "Could you clarify what you mean?")
                if not interactive:
                    return q
                print(f"\n[Agent asks] {q}")
                try:
                    reply = input("[Your answer] ").strip()
                except EOFError:
                    reply = ""
                if not reply:
                    return q
                # Restart with ONE clear question instead of continuing the
                # thread: combining the question with the user's answer puts
                # the model back on the normal, well-tested single-question
                # path. (Continuing the thread made it hallucinate results.)
                base = question.strip().rstrip("?").rstrip(".").strip()
                question = f"{base}, where that means {reply.rstrip('.')}?"
                print(f"\n[Question, clarified] {question}")
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": question},
                ]
                clarified = True
                break

            tool = AVAILABLE_TOOLS.get(name)
            result = tool(**args) if tool else {"error": f"Unknown tool: {name}"}
            print(f"[Tool result] {json.dumps(result)}")

            messages.append({"role": "tool", "tool_name": name, "content": json.dumps(result)})

        if clarified:
            continue  # the user answered: let the model decide again
        break  # tools ran; go explain the result

    # 3. Ask the model to explain the result in plain English.
    # The reminder is a guardrail against hallucination: without it the model
    # will sometimes dress up a wrong or failed tool result as a real answer.
    messages.append({
        "role": "user",
        "content": f"The question to answer is: {question} "
                   "Answer it using only the tool results above. If a tool result "
                   "contains the error 'Only SELECT queries are allowed', reply "
                   "with exactly this sentence and nothing else: 'The loans data "
                   "is read-only, so I cannot change or delete anything.' "
                   "For any other error, report what the error said; do not "
                   "invent a different explanation. "
                   "If the question asked for information the results do not "
                   "contain, say explicitly that the loans data does not "
                   "include it. The data never identifies people: if the question "
                   "asked WHO someone is, the only correct answer is that the "
                   "loans data does not identify borrowers. Do not answer a "
                   "different question instead.",
    })
    final = chat(model=MODEL, messages=messages, options={"temperature": 0})
    return final.message.content


if __name__ == "__main__":
    question = " ".join(sys.argv[1:]) or "How many loans are overdue?"
    print(f"[Question] {question}")
    print(f"\n[Answer] {ask(question, interactive=sys.stdin.isatty())}")
