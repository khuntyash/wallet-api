"""HTTP layer: validates input, calls the service, maps errors to status codes."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt

from wallet import db, service

MAX_ID = 2**63 - 1  # largest SQLite INTEGER
Amount = Annotated[StrictInt, Field(ge=1, le=10_000_000_000)]  # paise
AccountId = Annotated[StrictInt, Field(ge=1, le=MAX_ID)]
# Routes use {account_id:int}, which only matches digits, so "1_0" or "+1"
# get 404 instead of being read as another account.
AccountIdPath = Annotated[int, Path(ge=1, le=MAX_ID)]
IdempotencyKey = Annotated[str | None, Header(min_length=1, max_length=100)]

ERROR_STATUS = {
    service.AccountNotFound: 404,
    service.InsufficientFunds: 409,
    service.SameAccount: 422,
    service.IdempotencyKeyReused: 422,
}


class DepositIn(BaseModel):
    amount: Amount


class TransferIn(BaseModel):
    from_account_id: AccountId
    to_account_id: AccountId
    amount: Amount


def run_once(
    conn: sqlite3.Connection,
    key: str | None,
    request: Request,
    body: BaseModel,
    operation: Callable[[], dict],
):
    """Without a key, just run the operation. With a key, run it at most once."""
    if key is None:
        return operation()
    text = f"{request.method} {request.url.path} {json.dumps(body.model_dump(), sort_keys=True)}"
    request_hash = hashlib.sha256(text.encode()).hexdigest()
    status_code, result = service.run_idempotent(
        conn, key, request_hash, 201, operation
    )
    return JSONResponse(status_code=status_code, content=result)


def create_app(db_path: str | None = None) -> FastAPI:
    db_path = db_path or db.default_db_path()
    db.init_db(db_path)
    app = FastAPI(title="Wallet API")

    def get_conn():
        conn = db.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(get_conn)]

    @app.exception_handler(service.WalletError)
    def wallet_error(request: Request, exc: service.WalletError):
        return JSONResponse(
            status_code=ERROR_STATUS[type(exc)],
            content={"detail": {"code": exc.code, "message": str(exc)}},
        )

    # Plain "def" (not async): sqlite3 blocks, so FastAPI runs these in a thread pool.
    @app.post("/accounts", status_code=201)
    def create_account(conn: Conn):
        return service.create_account(conn)

    @app.get("/accounts/{account_id:int}")
    def get_account(account_id: AccountIdPath, conn: Conn):
        return service.get_account(conn, account_id)

    @app.post("/accounts/{account_id:int}/deposits", status_code=201)
    def deposit(
        account_id: AccountIdPath,
        body: DepositIn,
        request: Request,
        conn: Conn,
        idempotency_key: IdempotencyKey = None,
    ):
        return run_once(
            conn, idempotency_key, request, body,
            lambda: service.deposit(conn, account_id, body.amount),
        )

    @app.post("/transfers", status_code=201)
    def transfer(
        body: TransferIn,
        request: Request,
        conn: Conn,
        idempotency_key: IdempotencyKey = None,
    ):
        return run_once(
            conn, idempotency_key, request, body,
            lambda: service.transfer(
                conn, body.from_account_id, body.to_account_id, body.amount
            ),
        )

    return app
