"""Warehouse participant service (FastAPI, port 8081)."""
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
logger = logging.getLogger("warehouse")
NAIVE_RESERVATION = os.getenv("NAIVE_RESERVATION", "0") == "1"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS stock (
        product VARCHAR(64) PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        price INT NOT NULL,
        qty INT NOT NULL,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS warehouse_tx (
        tx_id VARCHAR(64) PRIMARY KEY,
        product VARCHAR(64) NULL,
        qty INT NOT NULL DEFAULT 0,
        state VARCHAR(16) NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_wh_state(state)
    ) ENGINE=InnoDB""",
]


class PrepareRequest(BaseModel):
    product: str = Field(min_length=1, max_length=64)
    qty: int = Field(gt=0)


class ReserveRequest(BaseModel):
    tx_id: str = Field(min_length=1, max_length=64)
    product: str = Field(min_length=1, max_length=64)
    qty: int = Field(gt=0)


class ReleaseRequest(BaseModel):
    tx_id: str = Field(min_length=1, max_length=64)


def ensure_schema() -> None:
    initialize_schema(SCHEMA)


def prepare(tx_id: str, product: str, qty: int) -> dict[str, str]:
    if not tx_id or not product or qty <= 0:
        return {"vote": "NO", "reason": "invalid_request"}
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM warehouse_tx WHERE tx_id=%s", (tx_id,))
            existing = cur.fetchone()
            if existing:
                if existing["state"] in ("PREPARED", "COMMITTED"):
                    conn.commit()
                    return {"vote": "YES"}
                conn.commit()
                return {"vote": "NO", "reason": "transaction_already_aborted"}

            try:
                cur.execute(
                    "INSERT INTO warehouse_tx(tx_id, product, qty, state) VALUES(%s,%s,%s,'PREPARING')",
                    (tx_id, product, qty),
                )
            except IntegrityError:
                conn.rollback()
                return {"vote": "NO", "reason": "duplicate_transaction"}

            if NAIVE_RESERVATION:
                # Deliberately unsafe check-then-act mode for the lab experiment only.
                cur.execute("SELECT qty FROM stock WHERE product=%s", (product,))
                row = cur.fetchone()
                time.sleep(0.2)
                if not row or row["qty"] < qty:
                    cur.execute("UPDATE warehouse_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
                    conn.commit()
                    return {"vote": "NO", "reason": "out_of_stock"}
                cur.execute("UPDATE stock SET qty=qty-%s WHERE product=%s", (qty, product))
            else:
                # One conditional UPDATE atomically checks and reserves stock.
                cur.execute(
                    "UPDATE stock SET qty=qty-%s WHERE product=%s AND qty >= %s",
                    (qty, product, qty),
                )
                if cur.rowcount != 1:
                    cur.execute("UPDATE warehouse_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
                    conn.commit()
                    return {"vote": "NO", "reason": "out_of_stock"}

            cur.execute("UPDATE warehouse_tx SET state='PREPARED' WHERE tx_id=%s", (tx_id,))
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


app = FastAPI(title="Lab 6 — Warehouse", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"service": "warehouse", "status": "ok"}


@app.post("/tx/{tx_id}/prepare", dependencies=[Depends(require_internal_token)])
def tx_prepare(tx_id: str, body: PrepareRequest) -> dict[str, Any]:
    try:
        return prepare(tx_id, body.product, body.qty)
    except Exception as exc:
        logger.exception("warehouse prepare failed tx_id=%s", tx_id)
        raise HTTPException(status_code=500, detail={"error": "service_error"}) from exc


@app.post("/tx/{tx_id}/commit", dependencies=[Depends(require_internal_token)])
def tx_commit(tx_id: str) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM warehouse_tx WHERE tx_id=%s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                conn.rollback()
                raise HTTPException(status_code=404, detail={"error": "unknown_transaction"})
            if row["state"] == "PREPARED":
                cur.execute("UPDATE warehouse_tx SET state='COMMITTED' WHERE tx_id=%s", (tx_id,))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM warehouse_tx WHERE tx_id=%s", (tx_id,))
            state = cur.fetchone()["state"]
        return {"state": state}
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        logger.exception("warehouse commit failed tx_id=%s", tx_id)
        raise HTTPException(status_code=500, detail={"error": "service_error"}) from exc
    finally:
        conn.close()


@app.post("/tx/{tx_id}/abort", dependencies=[Depends(require_internal_token)])
def tx_abort(tx_id: str) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM warehouse_tx WHERE tx_id=%s FOR UPDATE", (tx_id,))
            row = cur.fetchone()
            if not row:
                # Abort is idempotent even when prepare never reached this participant.
                cur.execute(
                    "INSERT INTO warehouse_tx(tx_id, product, qty, state) VALUES(%s,NULL,0,'ABORTED')",
                    (tx_id,),
                )
            elif row["state"] == "PREPARED":
                cur.execute("UPDATE stock SET qty=qty+%s WHERE product=%s", (row["qty"], row["product"]))
                cur.execute("UPDATE warehouse_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM warehouse_tx WHERE tx_id=%s", (tx_id,))
            state = cur.fetchone()["state"]
        return {"state": state}
    except Exception as exc:
        conn.rollback()
        logger.exception("warehouse abort failed tx_id=%s", tx_id)
        raise HTTPException(status_code=500, detail={"error": "service_error"}) from exc
    finally:
        conn.close()


@app.get("/tx/{tx_id}", dependencies=[Depends(require_internal_token)])
def tx_get(tx_id: str) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM warehouse_tx WHERE tx_id=%s", (tx_id,))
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
            cur.execute(
                "SELECT tx_id,state,created_at FROM warehouse_tx WHERE state=%s ORDER BY created_at",
                (state,),
            )
            return cur.fetchall()
    finally:
        conn.close()


@app.get("/internal/state", dependencies=[Depends(require_internal_token)])
def internal_state() -> dict[str, int]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT product, qty FROM stock ORDER BY product")
            rows = cur.fetchall()
        return {row["product"]: row["qty"] for row in rows}
    finally:
        conn.close()


@app.post("/internal/reset", dependencies=[Depends(require_internal_token)])
def internal_reset() -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM warehouse_tx")
            cur.execute(
                "INSERT INTO stock(product,name,price,qty) VALUES('p1','Зарядна станція',1000,10) "
                "ON DUPLICATE KEY UPDATE name=VALUES(name),price=VALUES(price),qty=10"
            )
            cur.execute("DELETE FROM stock WHERE product <> 'p1'")
        conn.commit()
        return {"status": "ok"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.post("/internal/reserve", dependencies=[Depends(require_internal_token)])
def level1_reserve(body: ReserveRequest) -> dict[str, str]:
    tx_id, product, qty = body.tx_id, body.product, body.qty
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT state FROM warehouse_tx WHERE tx_id=%s", (tx_id,))
            old = cur.fetchone()
            if old:
                if old["state"] == "COMMITTED":
                    conn.commit()
                    return {"state": "RESERVED"}
                conn.commit()
                raise HTTPException(status_code=409, detail={"error": "out_of_stock"})
            cur.execute(
                "INSERT INTO warehouse_tx(tx_id,product,qty,state) VALUES(%s,%s,%s,'PREPARING')",
                (tx_id, product, qty),
            )
            cur.execute("UPDATE stock SET qty=qty-%s WHERE product=%s AND qty >= %s", (qty, product, qty))
            if cur.rowcount != 1:
                cur.execute("UPDATE warehouse_tx SET state='ABORTED' WHERE tx_id=%s", (tx_id,))
                conn.commit()
                raise HTTPException(status_code=409, detail={"error": "out_of_stock"})
            cur.execute("UPDATE warehouse_tx SET state='COMMITTED' WHERE tx_id=%s", (tx_id,))
        conn.commit()
        return {"state": "RESERVED"}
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


@app.post("/internal/release", dependencies=[Depends(require_internal_token)])
def level1_release(body: ReleaseRequest) -> dict[str, str]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM warehouse_tx WHERE tx_id=%s FOR UPDATE", (body.tx_id,))
            row = cur.fetchone()
            if row and row["state"] == "COMMITTED":
                cur.execute("UPDATE stock SET qty=qty+%s WHERE product=%s", (row["qty"], row["product"]))
                cur.execute("UPDATE warehouse_tx SET state='ABORTED' WHERE tx_id=%s", (body.tx_id,))
        conn.commit()
        return {"state": "RELEASED"}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


