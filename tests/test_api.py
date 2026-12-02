import pytest
from fastapi.testclient import TestClient

from tests.conftest import balance, new_account
from wallet.api import create_app


def test_create_and_read_account(client):
    r = client.post("/accounts")
    assert r.status_code == 201
    assert r.json() == {"id": r.json()["id"], "balance": 0}

    r = client.get(f"/accounts/{r.json()['id']}")
    assert r.status_code == 200
    assert r.json()["balance"] == 0


def test_deposit(client):
    a = new_account(client)
    r = client.post(f"/accounts/{a}/deposits", json={"amount": 5000})
    assert r.status_code == 201
    assert r.json() == {"account_id": a, "balance": 5000}

    r = client.post(f"/accounts/{a}/deposits", json={"amount": 250})
    assert r.json() == {"account_id": a, "balance": 5250}


def test_transfer_succeeds(client):
    a = new_account(client, 10_000)
    b = new_account(client)

    r = client.post(
        "/transfers", json={"from_account_id": a, "to_account_id": b, "amount": 2500}
    )

    assert r.status_code == 201
    body = r.json()
    assert body == {
        "transfer_id": body["transfer_id"],
        "from_account_id": a,
        "to_account_id": b,
        "amount": 2500,
        "from_balance": 7500,
        "to_balance": 2500,
    }
    assert isinstance(body["transfer_id"], int)
    assert balance(client, a) == 7500
    assert balance(client, b) == 2500


def test_transfer_refused_when_insufficient_funds(client):
    a = new_account(client, 1000)
    b = new_account(client, 300)

    r = client.post(
        "/transfers", json={"from_account_id": a, "to_account_id": b, "amount": 1500}
    )

    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "insufficient_funds"
    assert balance(client, a) == 1000  # nothing moved
    assert balance(client, b) == 300


def test_transfer_of_whole_balance_is_allowed(client):
    a = new_account(client, 1000)
    b = new_account(client)
    r = client.post(
        "/transfers", json={"from_account_id": a, "to_account_id": b, "amount": 1000}
    )
    assert r.status_code == 201
    assert balance(client, a) == 0


def test_transfer_to_same_account_is_rejected(client):
    a = new_account(client, 1000)
    r = client.post(
        "/transfers", json={"from_account_id": a, "to_account_id": a, "amount": 100}
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "same_account"
    assert balance(client, a) == 1000


def test_unknown_account(client):
    a = new_account(client, 1000)

    r = client.get("/accounts/999")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "account_not_found"

    r = client.post("/accounts/999/deposits", json={"amount": 100})
    assert r.status_code == 404

    for body in (
        {"from_account_id": a, "to_account_id": 999, "amount": 100},
        {"from_account_id": 999, "to_account_id": a, "amount": 100},
    ):
        r = client.post("/transfers", json=body)
        assert r.status_code == 404
        assert r.json()["detail"]["code"] == "account_not_found"
    assert balance(client, a) == 1000


def test_malformed_or_huge_account_ids_never_reach_another_account(client):
    for _ in range(10):
        new_account(client)  # ids 1..10

    for bad in ("1_0", "+10", "10.0", "abc"):
        r = client.post(f"/accounts/{bad}/deposits", json={"amount": 100})
        assert r.status_code == 404
    assert balance(client, 10) == 0

    too_big = 2**63  # larger than any SQLite integer
    assert client.get(f"/accounts/{too_big}").status_code == 422
    r = client.post(
        "/transfers", json={"from_account_id": too_big, "to_account_id": 1, "amount": 1}
    )
    assert r.status_code == 422


@pytest.mark.parametrize("amount",[0, -5, 10.5, "100", True, None, 10_000_000_001])
def test_invalid_amounts(client, amount):
    a = new_account(client, 1000)
    b = new_account(client)

    r = client.post(f"/accounts/{a}/deposits", json={"amount": amount})
    assert r.status_code == 422
    r = client.post(
        "/transfers", json={"from_account_id": a, "to_account_id": b, "amount": amount}
    )
    assert r.status_code == 422
    assert balance(client, a) == 1000
    assert balance(client, b) == 0


def test_balance_survives_restart(db_path):
    first = TestClient(create_app(db_path))
    a = new_account(first, 4200)

    restarted = TestClient(create_app(db_path))  # new app, same database file
    assert balance(restarted, a) == 4200
