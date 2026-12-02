# Wallet API

A small wallet service: accounts hold a balance in paise, and money moves between them. Python, FastAPI and SQLite.

## Run it

Tested with Python 3.14.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m wallet                 # serves on http://127.0.0.1:8000 (docs at /docs)
```

Run the tests:

```bash
python -m pytest -q
```

Data is saved in `wallet.db` in the current folder. Set `WALLET_DB_PATH` to use another file.

## API

All amounts are whole numbers in paise (1 rupee = 100 paise).

| Method | Path | Body | Success | Errors |
|---|---|---|---|---|
| POST | `/accounts` | none | 201 `{"id", "balance": 0}` | |
| GET | `/accounts/{id}` | none | 200 `{"id", "balance"}` | 404, 422 |
| POST | `/accounts/{id}/deposits` | `{"amount"}` | 201 `{"account_id", "balance"}` | 404, 422 |
| POST | `/transfers` | `{"from_account_id", "to_account_id", "amount"}` | 201 `{"transfer_id", "from_account_id", "to_account_id", "amount", "from_balance", "to_balance"}` | 404, 409, 422 |

Error bodies look like `{"detail": {"code": "insufficient_funds", "message": "..."}}`.

- 404 `account_not_found`
- 409 `insufficient_funds`: the transfer would take a balance below zero. Nothing changes.
- 422 `same_account`: from and to are the same account.
- 422 `idempotency_key_reused`: see below.
- 422 with FastAPI's normal body: bad input. `amount` must be an integer from 1 to 10,000,000,000. `0`, `-5`, `10.5`, `"100"` and `true` are refused.

Deposits and transfers accept an optional `Idempotency-Key` header (1 to 100 characters).

`transfer_id` is the id of the row in the ledger table. Deposits also write to this table, so transfer ids can have gaps.

### Examples

On Windows PowerShell, write `curl.exe` instead of `curl`, and escape the quotes in the JSON (`"{\"amount\": 10000}"`).

```bash
curl -X POST http://127.0.0.1:8000/accounts
curl -X POST http://127.0.0.1:8000/accounts/1/deposits -H "Content-Type: application/json" -d '{"amount": 10000}'
curl -X POST http://127.0.0.1:8000/transfers -H "Content-Type: application/json" -H "Idempotency-Key: t-1" -d '{"from_account_id": 1, "to_account_id": 2, "amount": 2500}'
curl http://127.0.0.1:8000/accounts/1
```

## Design decisions

- **Integer paise.** Floats cannot store most decimal amounts exactly, so money is always an integer.
- **One transaction per transfer.** A transfer runs inside `BEGIN IMMEDIATE ... COMMIT`. `BEGIN IMMEDIATE` takes SQLite's write lock at the start, so two transfers never mix. Any error means `ROLLBACK`, so either both sides of a transfer happen or neither does.
- **Check and debit in one statement.** The debit is `UPDATE accounts SET balance = balance - ? WHERE id = ? AND balance >= ?`. If no row changes, the money is not there: roll back and return 409. The code never reads a balance in Python and writes it back later, because another request could change it in between.
- **`CHECK (typeof(balance) = 'integer' AND balance >= 0)`** on the table as a second guard. The `typeof` part matters because SQLite does not raise an error on integer overflow. It quietly stores a float instead.
- **Ledger.** Every deposit and transfer is a row in `transactions`. The tests check that each balance equals the ledger total.
- **Idempotency key in the same transaction.** The key lookup, the money movement and saving the key happen in one transaction. So money never moves without the key being saved, and two requests with the same key cannot both run. Same key and same request: the saved response is returned again and nothing changes. Same key with a different request (other amount, account or endpoint): 422.
- **Only successful responses are saved under a key.** If a request is refused (404, 409, 422), nothing is saved, and the client can retry later with the same key, for example after a deposit.
- **SQLite file.** Data survives a restart. One new connection per request, with WAL mode and a 5 second `busy_timeout`, so a request waits for the write lock instead of failing at once.
- **Layers.** `wallet/service.py` holds the rules as plain functions and knows nothing about HTTP. `wallet/api.py` checks the input and turns errors into status codes. `wallet/db.py` holds the schema and the transaction helper.
- Endpoints are plain `def`, not `async def`, because `sqlite3` blocks. FastAPI runs them in a thread pool.

## How I checked my work

- **Tests** (`python -m pytest -q`, 24 tests):
  - a transfer that works, and a transfer that is refused (409, both balances unchanged)
  - same account (422), unknown account (404 for read, deposit and transfer), invalid amounts (422), malformed or too large account ids
  - balance survives a restart: a new app on the same database file still sees it
  - idempotency: the same deposit or transfer sent twice has one effect; a key reused with a different body gives 422; a refused request can be retried with the same key
  - concurrency (`tests/test_concurrency.py`), with 20 real threads, each with its own database connection, all started at the same moment:
    - 5 accounts with 10,000 each, 1,000 random transfers. The total stays 50,000, no balance is negative, and every balance matches the ledger. (In one run: 890 transfers went through, 110 were refused.)
    - one account with 1,000 and 20 parallel transfers of 100. Exactly 10 succeed, and the account ends at 0.
    - the same transfer with the same `Idempotency-Key`, sent over HTTP by 20 threads at once. The money moves once, and all 20 get the same response.
  - An error inside a thread does not fail a test by itself, so the test helper collects these errors and fails if there are any.
  - I ran the concurrency tests 5 times in a row. They passed every time.
- **Manual run.** I started the server and used curl: create, deposit, transfer, a refused transfer, the same idempotent request twice, then I stopped the server, started it again and read the balances. They were the same.
- **Breaking the code on purpose.** I removed `AND balance >= ?` from the debit query. 4 tests failed (the refused transfer, both concurrency tests, and the idempotency retry test). Then I also removed the `CHECK` constraint: the same 4 failed, and the parallel test showed all 20 transfers going through (`assert 20 == 10`). I put both back.
- **Review.** I asked for an independent review that looked only for real bugs (money created or lost, open transactions, idempotency holes, wrong status codes, weak tests). It found one real bug: account ids in the URL were read loosely, so `POST /accounts/1_0/deposits` put money into account 10. Routes now accept only digits. It also found tests that still passed on broken code (for example, idempotency without a transaction), so I added tests for those and checked that each one now fails on the broken version. See the "Review fixes" commit.

When the tests run you may see a `StarletteDeprecationWarning` about `httpx`. It comes from the test client library, not from this code.

## What I'd change with more time

Move to Postgres. SQLite allows only one writer at a time, so all transfers wait in one line. With Postgres I would lock only the two account rows (`SELECT ... FOR UPDATE`, always the lower id first so two transfers cannot deadlock), and transfers between other accounts could run at the same time.

## Coding agent

Built with Claude Code as the coding agent. I wrote the design (endpoints, transaction rules, tests to write), reviewed the code, and checked it myself as described above.
