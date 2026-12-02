import sqlite3

from tests.conftest import balance, new_account


def ledger_rows(db_path, kind):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE kind = ?", (kind,)
        ).fetchone()[0]
    finally:
        conn.close()


def test_same_deposit_twice_has_one_effect(client):
    a = new_account(client)
    headers = {"Idempotency-Key": "dep-1"}

    r1 = client.post(f"/accounts/{a}/deposits", json={"amount": 700}, headers=headers)
    r2 = client.post(f"/accounts/{a}/deposits", json={"amount": 700}, headers=headers)

    assert r1.status_code == r2.status_code == 201
    assert r1.json() == r2.json() == {"account_id": a, "balance": 700}
    assert balance(client, a) == 700


def test_same_transfer_twice_moves_money_once(client, db_path):
    a = new_account(client, 1000)
    b = new_account(client)
    body = {"from_account_id": a, "to_account_id": b, "amount": 400}
    headers = {"Idempotency-Key": "tr-1"}

    r1 = client.post("/transfers", json=body, headers=headers)
    r2 = client.post("/transfers", json=body, headers=headers)

    assert r1.status_code == r2.status_code == 201
    assert r1.json() == r2.json()
    assert balance(client, a) == 600
    assert balance(client, b) == 400
    assert ledger_rows(db_path, "transfer") == 1


def test_key_reused_for_a_different_request_is_rejected(client):
    a = new_account(client, 1000)
    b = new_account(client)
    headers = {"Idempotency-Key": "k-1"}
    client.post(
        "/transfers",
        json={"from_account_id": a, "to_account_id": b, "amount": 100},
        headers=headers,
    )

    different_amount = client.post(
        "/transfers",
        json={"from_account_id": a, "to_account_id": b, "amount": 200},
        headers=headers,
    )
    different_endpoint = client.post(
        f"/accounts/{a}/deposits", json={"amount": 100}, headers=headers
    )
    client.post(f"/accounts/{a}/deposits", json={"amount": 100}, headers={"Idempotency-Key": "d"})
    different_account = client.post(
        f"/accounts/{b}/deposits", json={"amount": 100}, headers={"Idempotency-Key": "d"}
    )

    for r in (different_amount, different_endpoint, different_account):
        assert r.status_code == 422
        assert r.json()["detail"]["code"] == "idempotency_key_reused"
    assert balance(client, a) == 1000
    assert balance(client, b) == 100


def test_key_length_is_checked(client):
    a = new_account(client)
    url = f"/accounts/{a}/deposits"

    too_long = client.post(url, json={"amount": 5}, headers={"Idempotency-Key": "k" * 101})
    longest = client.post(url, json={"amount": 5}, headers={"Idempotency-Key": "k" * 100})

    assert too_long.status_code == 422
    assert longest.status_code == 201
    assert balance(client, a) == 5


def test_refused_request_is_not_stored_so_the_key_can_be_retried(client):
    a = new_account(client, 100)
    b = new_account(client)
    body = {"from_account_id": a, "to_account_id": b, "amount": 500}
    headers = {"Idempotency-Key": "retry-me"}

    assert client.post("/transfers", json=body, headers=headers).status_code == 409
    client.post(f"/accounts/{a}/deposits", json={"amount": 400})
    r = client.post("/transfers", json=body, headers=headers)

    assert r.status_code == 201
    assert balance(client, a) == 0
    assert balance(client, b) == 500
