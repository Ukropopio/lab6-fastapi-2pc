"""Bank participant service (FastAPI, port 8082)."""
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field
from pymysql.err import IntegrityError

from services.common.db import connect, initialize_schema
from services.common.http_utils import require_internal_token

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("bank")
NAIVE_CHARGE = os.getenv("NAIVE_CHARGE", "0") == "1"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS accounts (
        user_id VARCHAR(64) PRIMARY KEY,
        balance BIGINT NOT NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS bank_tx (
        tx_id VARCHAR(64) PRIMARY KEY,
        user_id VARCHAR(64) NULL,
        amount BIGINT NOT NULL DEFAULT 0,
        state VARCHAR(16) NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_bank_state(state)
    ) ENGINE=InnoDB""",
]


class PrepareRequest(BaseModel):
    user: str = Field(min_length=1, max_length=64)
    amount: int = Field(gt=0)


class ChargeRequest(BaseModel):
    tx_id: str = Field(min_length=1, max_length=64)
    user: str = Field(min_length=1, max_length=64)
    amount: int = Field(gt=0)


class RefundRequest(BaseModel):
    tx_id: str = Field(min_length=1, max_length=64)


def ensure_schema() -> None:
    initialize_schema(SCHEMA)


def prepare(tx_id: str, user_id: str, amount: int) -> dict[str, str]:
    if not tx_id or not user_id or amount <= 0:
        return {"vote": "NO", "reason": "invalid_request"}
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM bank_tx WHERE tx_id=%s", (tx_id,))
            existing = cur.fetchone()
            if existing:
                if existing["state"] in ("PREPARED", "COMMITTED"):
                    conn.commit()
                    return {"vote": "YES"}
                conn.commit()
                return {"vote": "NO", "reason": "transaction_already_aborted"}
            try:
                cur.execute(
                    "INSERT INTO bank_tx(tx_id,user_id,amount,state) VALUES(%s,%s,%s,'PREPARING')",
                    (tx_id, user_id, amount),
                )
            except IntegrityError:
                conn.rollback()
                return {"vote": "NO", "reason": "duplicate_transaction"}

            if NAIVE_CHARGE:
                # Deliberately unsafe check-then-act mode for the lab experiment only.
                cur.execute("SELECT balance FROM accounts WHERE user_id=%s", (user_id,))
                row = cur.fetchone()
                time.sleep(0.2)
                if not row or row["balance"] < amount:
                    cur.execute("UPDATE bank_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
                    conn.commit()
                    return {"vote": "NO", "reason": "insufficient_funds"}
                cur.execute("UPDATE accounts SET balance=balance-%s WHERE user_id=%s", (amount, user_id))
            else:
                cur.execute(
                    "UPDATE accounts SET balance=balance-%s WHERE user_id=%s AND balance >= %s",
                    (amount, user_id, amount),
                )
                if cur.rowcount != 1:
                    cur.execute("UPDATE bank_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
                    conn.commit()
                    return {"vote": "NO", "reason": "insufficient_funds"}
            cur.execute("UPDATE bank_tx SET state='PREPARED' WHERE tx_id=%s", (tx_id,))
        conn.commit()
        return {"vote": "YES"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_schema()
    yield


app = FastAPI(title="Lab 6 — Bank", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"service": "bank", "status": "ok"}


@app.post("/tx/{tx_id}/prepare", dependencies=[Depends(require_internal_token)])
def tx_prepare(tx_id: str, body: PrepareRequest) -> dict[str, Any]:
    try:
        return prepare(tx_id, body.user, body.amount)
    except Exception as exc:
        logger.exception("bank prepare failed tx_id=%s", tx_id)
        raise HTTPException(status_code=500, detail={"error": "service_error"}) from exc


@app.post("/tx/{tx_id}/commit", dependencies=[Depends(require_internal_token)])
def tx_commit(tx_id: str) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bank_tx WHERE tx_id=%s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                conn.rollback()
                raise HTTPException(status_code=404, detail={"error": "unknown_transaction"})
            if row["state"] == "PREPARED":
                cur.execute("UPDATE bank_tx SET state='COMMITTED' WHERE tx_id=%s", (tx_id,))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM bank_tx WHERE tx_id=%s", (tx_id,))
            state = cur.fetchone()["state"]
        return {"state": state}
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        logger.exception("bank commit failed tx_id=%s", tx_id)
        raise HTTPException(status_code=500, detail={"error": "service_error"}) from exc
    finally:
        conn.close()


@app.post("/tx/{tx_id}/abort", dependencies=[Depends(require_internal_token)])
def tx_abort(tx_id: str) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bank_tx WHERE tx_id=%s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                cur.execute(
                    "INSERT INTO bank_tx(tx_id,user_id,amount,state) VALUES(%s,NULL,0,'ABORTED')",
                    (tx_id,),
                )
            elif row["state"] == "PREPARED":
                cur.execute("UPDATE accounts SET balance=balance+%s WHERE user_id=%s", (row["amount"], row["user_id"]))
                cur.execute("UPDATE bank_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM bank_tx WHERE tx_id=%s", (tx_id,))
            state = cur.fetchone()["state"]
        return {"state": state}
    except Exception as exc:
        conn.rollback()
        logger.exception("bank abort failed tx_id=%s", tx_id)
        raise HTTPException(status_code=500, detail={"error": "service_error"}) from exc
    finally:
        conn.close()


@app.get("/tx/{tx_id}", dependencies=[Depends(require_internal_token)])
def tx_get(tx_id: str) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM bank_tx WHERE tx_id=%s", (tx_id,))
            row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"error": "not_found"})
        return {"state": row["state"]}
    finally:
        conn.close()


@app.get("/internal/transactions", dependencies=[Depends(require_internal_token)])
def internal_transactions(state: str = Query(default="PREPARED")) -> list[dict[str, Any]]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT tx_id,state,created_at FROM bank_tx WHERE state=%s ORDER BY created_at", (state,))
            return cur.fetchall()
    finally:
        conn.close()


@app.get("/internal/state", dependencies=[Depends(require_internal_token)])
def internal_state() -> dict[str, int]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, balance FROM accounts ORDER BY user_id")
            rows = cur.fetchall()
        return {row["user_id"]: row["balance"] for row in rows}
    finally:
        conn.close()


@app.post("/internal/reset", dependencies=[Depends(require_internal_token)])
def internal_reset() -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM bank_tx")
            cur.execute("DELETE FROM accounts")
            cur.executemany(
                "INSERT INTO accounts(user_id,balance) VALUES(%s,1500)",
                [(f"u{i}",) for i in range(1, 21)],
            )
        conn.commit()
        return {"status": "ok"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post("/internal/charge", dependencies=[Depends(require_internal_token)])
def level1_charge(body: ChargeRequest) -> dict[str, str]:
    tx_id, user_id, amount = body.tx_id, body.user, body.amount
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM bank_tx WHERE tx_id=%s", (tx_id,))
            old = cur.fetchone()
            if old:
                if old["state"] == "COMMITTED":
                    conn.commit()
                    return {"state": "CHARGED"}
                conn.commit()
                raise HTTPException(status_code=402, detail={"error": "insufficient_funds"})
            cur.execute(
                "INSERT INTO bank_tx(tx_id,user_id,amount,state) VALUES(%s,%s,%s,'PREPARING')",
                (tx_id, user_id, amount),
            )
            cur.execute(
                "UPDATE accounts SET balance=balance-%s WHERE user_id=%s AND balance >= %s",
                (amount, user_id, amount),
            )
            if cur.rowcount != 1:
                cur.execute("UPDATE bank_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
                conn.commit()
                raise HTTPException(status_code=402, detail={"error": "insufficient_funds"})
            cur.execute("UPDATE bank_tx SET state='COMMITTED' WHERE tx_id=%s", (tx_id,))
        conn.commit()
        return {"state": "CHARGED"}
    except HTTPException:
        raise
    except IntegrityError as exc:
        conn.rollback()
        raise HTTPException(status_code=409, detail={"error": "duplicate_transaction"}) from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post("/internal/refund", dependencies=[Depends(require_internal_token)])
def level1_refund(body: RefundRequest) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bank_tx WHERE tx_id=%s FOR UPDATE", (body.tx_id,))
            row = cur.fetchone()
            if row and row["state"] == "COMMITTED":
                cur.execute("UPDATE accounts SET balance=balance+%s WHERE user_id=%s", (row["amount"], row["user_id"]))
                cur.execute("UPDATE bank_tx SET state='ABORTED' WHERE tx_id=%s", (body.tx_id,))
        conn.commit()
        return {"state": "REFUNDED"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


