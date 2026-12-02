"""Real threads started together. Each thread has its own connection or client."""

import random
import threading
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from wallet import db, service
from wallet.api import create_app

THREADS = 20


@pytest.fixture
def conn(db_path):
    db.init_db(db_path)
    c = db.connect(db_path)
    yield c
    c.close()


def run_in_threads(work):
    """Run work(index) in THREADS threads that start at the same moment.

    Any unexpected exception in a thread is collected and fails the test
    (an exception inside a thread does not fail a test by itself).
    """
    barrier = threading.Barrier(THREADS)
    errors = []

    def worker(index):
        try:
            barrier.wait(timeout=30)
            work(index)
        except BaseException as exc:
            errors.append(exc)
            barrier.abort()  # don't leave the other threads waiting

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

    def work(index):
        rng = random.Random(index)
        with closing(db.connect(db_path)) as thread_conn:  # own connection
            for _ in range(50):
                from_id, to_id = rng.sample(ids, 2)  # never the same account
                try:
                    service.transfer(thread_conn, from_id, to_id, rng.randint(1, 3000))
                    successes.append(1)
                except service.InsufficientFunds:
                    refusals.append(1)

    run_in_threads(work)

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

    def work(index):
        with closing(db.connect(db_path)) as thread_conn:
            try:
                service.transfer(thread_conn, a, b, 100)
                successes.append(1)
            except service.InsufficientFunds:
                refusals.append(1)

    run_in_threads(work)

    assert len(successes) == 10
    assert len(refusals) == 10
    assert service.get_account(conn, a)["balance"] == 0
    assert service.get_account(conn, b)["balance"] == 1000


def test_same_idempotent_transfer_sent_at_once_moves_money_once(conn, db_path):
    app = create_app(db_path)
    a = service.create_account(conn)["id"]
    b = service.create_account(conn)["id"]
    service.deposit(conn, a, 1000)
    body = {"from_account_id": a, "to_account_id": b, "amount": 100}
    responses = []

    def work(index):
        client = TestClient(app)  # own client; the app opens a connection per request
        responses.append(
            client.post("/transfers", json=body, headers={"Idempotency-Key": "same"})
        )

    run_in_threads(work)

    assert [r.status_code for r in responses] == [201] * THREADS
    assert len({r.text for r in responses}) == 1  # everyone got the same answer
    assert service.get_account(conn, a)["balance"] == 900
    assert service.get_account(conn, b)["balance"] == 100
    rows = conn.execute("SELECT COUNT(*) FROM transactions WHERE kind = 'transfer'")
    assert rows.fetchone()[0] == 1
