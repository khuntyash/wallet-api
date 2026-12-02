"""Real threads, each with its own SQLite connection, calling the service layer."""

import random
import threading

import pytest

from wallet import db, service

THREADS = 20


@pytest.fixture
def conn(db_path):
    db.init_db(db_path)
    c = db.connect(db_path)
    yield c
    c.close()


def run_in_threads(db_path, work):
    """Run work(conn, index) in THREADS threads that start at the same moment.

    Each thread opens its own connection. Any unexpected exception in a
    thread is collected and fails the test (threads do not fail tests alone).
    """
    barrier = threading.Barrier(THREADS)
    errors = []

    def worker(index):
        conn = None
        try:
            conn = db.connect(db_path)
            barrier.wait(timeout=30)
            work(conn, index)
        except BaseException as exc:
            errors.append(exc)
            barrier.abort()  # don't leave the other threads waiting
        finally:
            if conn is not None:
                conn.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [], errors


def test_no_money_created_or_destroyed(conn, db_path):
    ids = [service.create_account(conn)["id"] for _ in range(5)]
    for account_id in ids:
        service.deposit(conn, account_id, 10_000)
    successes, refusals = [], []

    def work(thread_conn, index):
        rng = random.Random(index)
        for _ in range(50):
            from_id, to_id = rng.sample(ids, 2)  # never the same account
            try:
                service.transfer(thread_conn, from_id, to_id, rng.randint(1, 3000))
                successes.append(1)
            except service.InsufficientFunds:
                refusals.append(1)

    run_in_threads(db_path, work)

    balances = {i: service.get_account(conn, i)["balance"] for i in ids}
    assert sum(balances.values()) == 50_000
    assert all(b >= 0 for b in balances.values())
    assert len(successes) + len(refusals) == THREADS * 50
    assert len(successes) > 0
    transfer_rows = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE kind = 'transfer'"
    ).fetchone()[0]
    assert transfer_rows == len(successes)

    # Every balance must match the ledger: money in minus money out.
    for account_id in ids:
        money_in, money_out = conn.execute(
            "SELECT"
            " COALESCE(SUM(CASE WHEN to_account_id = ? THEN amount END), 0),"
            " COALESCE(SUM(CASE WHEN from_account_id = ? THEN amount END), 0)"
            " FROM transactions",
            (account_id, account_id),
        ).fetchone()
        assert balances[account_id] == money_in - money_out


def test_parallel_overdraft_is_impossible(conn, db_path):
    a = service.create_account(conn)["id"]
    b = service.create_account(conn)["id"]
    service.deposit(conn, a, 1000)
    successes, refusals = [], []

    def work(thread_conn, index):
        try:
            service.transfer(thread_conn, a, b, 100)
            successes.append(1)
        except service.InsufficientFunds:
            refusals.append(1)

    run_in_threads(db_path, work)

    assert len(successes) == 10
    assert len(refusals) == 10
    assert service.get_account(conn, a)["balance"] == 0
    assert service.get_account(conn, b)["balance"] == 1000
