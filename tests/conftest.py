import pytest
from fastapi.testclient import TestClient

from wallet.api import create_app


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "wallet.db")


@pytest.fixture
def client(db_path):
    return TestClient(create_app(db_path))


def new_account(client, balance=0):
    """Create an account, optionally deposit into it, and return its id."""
    account_id = client.post("/accounts").json()["id"]
    if balance:
        r = client.post(f"/accounts/{account_id}/deposits", json={"amount": balance})
        assert r.status_code == 201
    return account_id


def balance(client, account_id):
    return client.get(f"/accounts/{account_id}").json()["balance"]
