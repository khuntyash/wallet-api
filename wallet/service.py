"""Wallet rules. Plain functions on a sqlite3 connection; no HTTP here.

All amounts are integers in paise.
"""

import sqlite3

from wallet.db import transaction


class WalletError(Exception):
    code = "wallet_error"


class AccountNotFound(WalletError):
    code = "account_not_found"

    def __init__(self, account_id: int):
        super().__init__(f"Account {account_id} does not exist")


class InsufficientFunds(WalletError):
    code = "insufficient_funds"

    def __init__(self, account_id: int, amount: int):
        super().__init__(f"Account {account_id} has less than {amount} paise")


class SameAccount(WalletError):
    code = "same_account"

    def __init__(self):
        super().__init__("Cannot transfer to the same account")


def create_account(conn: sqlite3.Connection) -> dict:
    cur = conn.execute("INSERT INTO accounts (balance) VALUES (0)")
    return {"id": cur.lastrowid, "balance": 0}


def get_account(conn: sqlite3.Connection, account_id: int) -> dict:
    row = conn.execute(
        "SELECT id, balance FROM accounts WHERE id = ?", (account_id,)
    ).fetchone()
    if row is None:
        raise AccountNotFound(account_id)
    return {"id": row[0], "balance": row[1]}


def _balance(conn: sqlite3.Connection, account_id: int) -> int:
    return conn.execute(
        "SELECT balance FROM accounts WHERE id = ?", (account_id,)
    ).fetchone()[0]


def deposit(conn: sqlite3.Connection, account_id: int, amount: int) -> dict:
    with transaction(conn):
        cur = conn.execute(
            "UPDATE accounts SET balance = balance + ? WHERE id = ?",
            (amount, account_id),
        )
        if cur.rowcount == 0:
            raise AccountNotFound(account_id)
        conn.execute(
            "INSERT INTO transactions (kind, from_account_id, to_account_id, amount)"
            " VALUES ('deposit', NULL, ?, ?)",
            (account_id, amount),
        )
        return {"account_id": account_id, "balance": _balance(conn, account_id)}


def transfer(conn: sqlite3.Connection, from_id: int, to_id: int, amount: int) -> dict:
    if from_id == to_id:
        raise SameAccount()
    with transaction(conn):
        for account_id in (from_id, to_id):
            if conn.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
            ).fetchone() is None:
                raise AccountNotFound(account_id)

        # Check and debit in ONE statement: the row only changes if the money is there.
        debit = conn.execute(
            "UPDATE accounts SET balance = balance - ? WHERE id = ? AND balance >= ?",
            (amount, from_id, amount),
        )
        if debit.rowcount == 0:
            raise InsufficientFunds(from_id, amount)  # transaction() rolls back

        conn.execute(
            "UPDATE accounts SET balance = balance + ? WHERE id = ?", (amount, to_id)
        )
        ledger = conn.execute(
            "INSERT INTO transactions (kind, from_account_id, to_account_id, amount)"
            " VALUES ('transfer', ?, ?, ?)",
            (from_id, to_id, amount),
        )
        return {
            "transfer_id": ledger.lastrowid,
            "from_account_id": from_id,
            "to_account_id": to_id,
            "amount": amount,
            "from_balance": _balance(conn, from_id),
            "to_balance": _balance(conn, to_id),
        }
