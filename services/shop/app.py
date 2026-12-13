"""Shop API and durable 2PC coordinator (FastAPI, port 8080)."""
import json
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from services.common.db import connect, initialize_schema
from services.common.config import WAREHOUSE_URL, BANK_URL, S3_BUCKET, AWS_REGION
from services.common.http_utils import internal_headers

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("shop")
PROTOCOL = os.getenv("PROTOCOL", "2pc").lower()
DECISION_DELAY = max(0, int(os.getenv("DECISION_DELAY", "0")))
REQUEST_TIMEOUT = float(os.getenv("SERVICE_TIMEOUT", "3"))
STOP_WORKER = threading.Event()
WORKER_THREAD: Optional[threading.Thread] = None

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS orders (
        order_id VARCHAR(64) PRIMARY KEY,
        tx_id VARCHAR(64) NOT NULL,
        user_id VARCHAR(64) NOT NULL,
        product VARCHAR(64) NOT NULL,
        qty INT NOT NULL,
        amount BIGINT NOT NULL,
        status VARCHAR(16) NOT NULL,
        receipt_uploaded TINYINT(1) NOT NULL DEFAULT 0,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        UNIQUE KEY uq_orders_tx(tx_id), INDEX idx_orders_status(status)
    ) ENGINE=InnoDB""",
    """CREATE TABLE IF NOT EXISTS tx_log (
        tx_id VARCHAR(64) PRIMARY KEY,
        order_id VARCHAR(64) NOT NULL,
        decision VARCHAR(16) NOT NULL DEFAULT 'STARTED',
        warehouse_vote VARCHAR(16) NULL,
        bank_vote VARCHAR(16) NULL,
        warehouse_acked TINYINT(1) NOT NULL DEFAULT 0,
        bank_acked TINYINT(1) NOT NULL DEFAULT 0,
        failure_reason VARCHAR(64) NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_tx_decision(decision)
    ) ENGINE=InnoDB""",
]


class OrderRequest(BaseModel):
    user: str = Field(min_length=1, max_length=64)
    product: str = Field(min_length=1, max_length=64)
    qty: int = Field(default=1, gt=0)


def ensure_schema() -> None:
    initialize_schema(SCHEMA)
    # Idempotent migration for an existing local database created by an earlier
    # revision of the lab project (the initial tx_log did not track acknowledgements).
    conn = connect()
    try:
        with conn.cursor() as cur:
            for column in ("warehouse_acked", "bank_acked"):
                cur.execute("SHOW COLUMNS FROM tx_log LIKE %s", (column,))
                if not cur.fetchone():
                    cur.execute(
                        f"ALTER TABLE tx_log ADD COLUMN {column} TINYINT(1) NOT NULL DEFAULT 0"
                    )
            # Upgrade rows from the initial revision where an undecided row was NULL.
            cur.execute("UPDATE tx_log SET decision='STARTED' WHERE decision IS NULL")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def db_create_order(order_id: str, tx_id: str, user: str, product: str, qty: int, amount: int, with_log: bool = True) -> None:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO orders(order_id,tx_id,user_id,product,qty,amount,status) VALUES(%s,%s,%s,%s,%s,%s,'PENDING')",
                (order_id, tx_id, user, product, qty, amount),
            )
            if with_log:
                cur.execute(
                    "INSERT INTO tx_log(tx_id,order_id,decision) VALUES(%s,%s,'STARTED')",
                    (tx_id, order_id),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def db_record_decision(tx_id: str, decision: str, warehouse_vote: Optional[str] = None,
                       bank_vote: Optional[str] = None, failure_reason: Optional[str] = None) -> None:
    """Persist the irrevocable coordinator decision before contacting participants."""
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tx_log SET decision=%s, warehouse_vote=COALESCE(%s,warehouse_vote), "
                "bank_vote=COALESCE(%s,bank_vote), failure_reason=%s "
                "WHERE tx_id=%s AND (decision IS NULL OR decision='STARTED')",
                (decision, warehouse_vote, bank_vote, failure_reason, tx_id),
            )
            cur.execute(
                "UPDATE orders SET status=%s WHERE tx_id=%s AND status='PENDING'",
                ("CONFIRMED" if decision == "COMMIT" else "FAILED", tx_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def db_set_order_status(order_id: str, status: str) -> None:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE orders SET status=%s WHERE order_id=%s", (status, order_id))
        conn.commit()
    finally:
        conn.close()


def participant_call(base: str, path: str, payload: Optional[dict[str, Any]] = None, method: str = "POST"):
    url = f"{base}{path}"
    if method == "GET":
        response = requests.get(url, headers=internal_headers(), timeout=REQUEST_TIMEOUT)
    else:
        response = requests.post(url, json=payload or {}, headers=internal_headers(), timeout=REQUEST_TIMEOUT)
    try:
        data = response.json()
    except ValueError:
        data = {}
    return response.status_code, data


def send_prepare(base: str, tx_id: str, payload: dict[str, Any]) -> dict[str, str]:
    try:
        code, data = participant_call(base, f"/tx/{tx_id}/prepare", payload)
        if code == 200 and data.get("vote") in ("YES", "NO"):
            return data
        return {"vote": "ERROR", "reason": f"http_{code}"}
    except requests.RequestException as exc:
        logger.warning("prepare unavailable tx=%s service=%s error=%s", tx_id, base, exc)
        return {"vote": "ERROR", "reason": "service_unavailable"}


def send_decision(base: str, tx_id: str, decision: str) -> bool:
    target_state = "COMMITTED" if decision == "COMMIT" else "ABORTED"
    action = "commit" if decision == "COMMIT" else "abort"
    try:
        get_code, get_data = participant_call(base, f"/tx/{tx_id}", method="GET")
        if get_code == 200 and get_data.get("state") == target_state:
            return True
        code, data = participant_call(base, f"/tx/{tx_id}/{action}", {})
        return code == 200 and data.get("state") == target_state
    except requests.RequestException as exc:
        logger.warning("decision delivery pending tx=%s service=%s error=%s", tx_id, base, exc)
        return False


def mark_participant_ack(tx_id: str, participant: str) -> None:
    column = "warehouse_acked" if participant == "warehouse" else "bank_acked"
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"UPDATE tx_log SET {column}=1 WHERE tx_id=%s", (tx_id,))
        conn.commit()
    finally:
        conn.close()


def decision_dispatch(tx_id: str, decision: str, attempts: int = 1) -> None:
    targets = (("warehouse", WAREHOUSE_URL), ("bank", BANK_URL))
    for participant, base in targets:
        for attempt in range(attempts):
            if send_decision(base, tx_id, decision):
                mark_participant_ack(tx_id, participant)
                break
            time.sleep(min(2 ** attempt, 5))


def load_pending_decisions(limit: int = 100) -> list[dict[str, Any]]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tx_id,decision,warehouse_acked,bank_acked FROM tx_log "
                "WHERE decision IN ('COMMIT','ABORT') AND (warehouse_acked=0 OR bank_acked=0) "
                "ORDER BY created_at LIMIT %s",
                (limit,),
            )
            return cur.fetchall()
    finally:
        conn.close()


def load_order_for_receipt(order_id: str) -> Optional[dict[str, Any]]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM orders WHERE order_id=%s", (order_id,))
            return cur.fetchone()
    finally:
        conn.close()


def try_upload_receipt(order: dict[str, Any]) -> None:
    receipt = {
        "order_id": order["order_id"], "tx_id": order["tx_id"],
        "user": order["user_id"], "product": order["product"],
        "qty": order["qty"], "amount": order["amount"],
        "status": order["status"], "created_at": str(order["created_at"]),
    }
    body = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
    if S3_BUCKET:
        import boto3
        boto3.client("s3", region_name=AWS_REGION).put_object(
            Bucket=S3_BUCKET, Key=f"receipts/{order['order_id']}.json",
            Body=body, ContentType="application/json; charset=utf-8",
        )
    else:
        os.makedirs("local_s3/receipts", exist_ok=True)
        with open(f"local_s3/receipts/{order['order_id']}.json", "wb") as file:
            file.write(body)
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE orders SET receipt_uploaded=1 WHERE order_id=%s", (order["order_id"],))
        conn.commit()
    finally:
        conn.close()


def background_worker() -> None:
    while not STOP_WORKER.is_set():
        try:
            # Retry only unacknowledged participant decisions; acknowledged old rows
            # cannot starve newer work because they are excluded from this query.
            for tx in load_pending_decisions():
                decision_dispatch(tx["tx_id"], tx["decision"], attempts=1)
            conn = connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT * FROM orders WHERE status='CONFIRMED' AND receipt_uploaded=0 "
                        "ORDER BY created_at LIMIT 50"
                    )
                    orders = cur.fetchall()
                for order in orders:
                    try:
                        try_upload_receipt(order)
                    except Exception:
                        logger.exception("receipt upload will retry order_id=%s", order["order_id"])
            finally:
                conn.close()
        except Exception:
            logger.exception("background reconciliation iteration failed")
        STOP_WORKER.wait(5)


def recover_started_transactions() -> None:
    """Any STARTED row with no durable decision is aborted after coordinator restart."""
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT tx_id FROM tx_log WHERE decision IS NULL OR decision='STARTED' FOR UPDATE")
            rows = cur.fetchall()
            if rows:
                ids = [row["tx_id"] for row in rows]
                placeholders = ",".join(["%s"] * len(ids))
                cur.execute(
                    f"UPDATE tx_log SET decision='ABORT', failure_reason='coordinator_recovery' "
                    f"WHERE tx_id IN ({placeholders})",
                    ids,
                )
                cur.execute(
                    f"UPDATE orders SET status='FAILED' WHERE tx_id IN ({placeholders}) AND status='PENDING'",
                    ids,
                )
                logger.warning("Recovery marked %d undecided transaction(s) ABORT", len(ids))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def start_worker() -> threading.Thread:
    STOP_WORKER.clear()
    thread = threading.Thread(target=background_worker, daemon=True, name="2pc-recovery-worker")
    thread.start()
    return thread


def perform_2pc(user: str, product: str, qty: int, amount: int) -> JSONResponse:
    order_id, tx_id = str(uuid.uuid4()), str(uuid.uuid4())
    db_create_order(order_id, tx_id, user, product, qty, amount, with_log=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        future_wh = pool.submit(send_prepare, WAREHOUSE_URL, tx_id, {"product": product, "qty": qty})
        future_bank = pool.submit(send_prepare, BANK_URL, tx_id, {"user": user, "amount": amount})
        wh_vote, bank_vote = future_wh.result(), future_bank.result()

    if DECISION_DELAY:
        # This endpoint is synchronous and FastAPI runs it in a worker thread;
        # sleeping here does not block the event loop or unrelated requests.
        time.sleep(DECISION_DELAY)

    all_yes = wh_vote.get("vote") == "YES" and bank_vote.get("vote") == "YES"
    decision = "COMMIT" if all_yes else "ABORT"
    reasons = [wh_vote.get("reason"), bank_vote.get("reason")]
    failure_reason = next((reason for reason in reasons if reason), None)
    db_record_decision(tx_id, decision, wh_vote.get("vote"), bank_vote.get("vote"), failure_reason)

    # Durable coordinator decision is recorded before phase-2 delivery.
    decision_dispatch(tx_id, decision, attempts=1)
    if decision == "COMMIT":
        try:
            receipt_order = load_order_for_receipt(order_id)
            if receipt_order and not receipt_order["receipt_uploaded"]:
                try_upload_receipt(receipt_order)
        except Exception:
            # The confirmed row remains durable; background_worker retries S3 delivery.
            logger.exception("receipt upload deferred to background retry order_id=%s", order_id)
        return JSONResponse({"order_id": order_id, "status": "CONFIRMED"}, status_code=201)
    if wh_vote.get("reason") == "out_of_stock":
        return JSONResponse({"error": "out_of_stock", "order_id": order_id}, status_code=409)
    if bank_vote.get("reason") == "insufficient_funds":
        return JSONResponse({"error": "insufficient_funds", "order_id": order_id}, status_code=402)
    return JSONResponse({"error": "service_unavailable", "order_id": order_id}, status_code=503)


def perform_level1(user: str, product: str, qty: int, amount: int) -> JSONResponse:
    order_id = str(uuid.uuid4())
    tx_id = order_id
    db_create_order(order_id, tx_id, user, product, qty, amount, with_log=False)
    try:
        code, _ = participant_call(
            WAREHOUSE_URL, "/internal/reserve",
            {"tx_id": tx_id, "product": product, "qty": qty},
        )
    except requests.RequestException:
        db_set_order_status(order_id, "FAILED")
        return JSONResponse({"error": "service_unavailable"}, status_code=503)
    if code == 409:
        db_set_order_status(order_id, "FAILED")
        return JSONResponse({"error": "out_of_stock"}, status_code=409)
    if code != 200:
        db_set_order_status(order_id, "FAILED")
        return JSONResponse({"error": "service_unavailable"}, status_code=503)
    try:
        code, _ = participant_call(
            BANK_URL, "/internal/charge",
            {"tx_id": tx_id, "user": user, "amount": amount},
        )
    except requests.RequestException:
        participant_call(WAREHOUSE_URL, "/internal/release", {"tx_id": tx_id})
        db_set_order_status(order_id, "FAILED")
        return JSONResponse({"error": "service_unavailable"}, status_code=503)
    if code == 402:
        participant_call(WAREHOUSE_URL, "/internal/release", {"tx_id": tx_id})
        db_set_order_status(order_id, "FAILED")
        return JSONResponse({"error": "insufficient_funds"}, status_code=402)
    if code != 200:
        participant_call(WAREHOUSE_URL, "/internal/release", {"tx_id": tx_id})
        db_set_order_status(order_id, "FAILED")
        return JSONResponse({"error": "service_unavailable"}, status_code=503)
    db_set_order_status(order_id, "CONFIRMED")
    return JSONResponse({"order_id": order_id, "status": "CONFIRMED"}, status_code=201)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global WORKER_THREAD
    ensure_schema()
    recover_started_transactions()
    WORKER_THREAD = start_worker()
    try:
        yield
    finally:
        STOP_WORKER.set()
        if WORKER_THREAD:
            WORKER_THREAD.join(timeout=3)


app = FastAPI(title="Lab 6 — Shop coordinator", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"service": "shop", "status": "ok", "protocol": PROTOCOL}


@app.post("/orders")
def create_order(body: OrderRequest):
    if body.product != "p1":
        raise HTTPException(status_code=404, detail={"error": "unknown_product"})
    amount = 1000 * body.qty
    try:
        if PROTOCOL == "1":
            return perform_level1(body.user, body.product, body.qty, amount)
        return perform_2pc(body.user, body.product, body.qty, amount)
    except Exception:
        logger.exception("order processing failed")
        return JSONResponse({"error": "service_unavailable"}, status_code=503)


@app.get("/orders/{order_id}")
def get_order(order_id: str) -> dict[str, Any]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT order_id,user_id AS user,product,qty,status FROM orders WHERE order_id=%s",
                (order_id,),
            )
            row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail={"error": "not_found"})
        return row
    finally:
        conn.close()


@app.get("/state")
def get_state() -> dict[str, Any]:
    try:
        wh_code, stock = participant_call(WAREHOUSE_URL, "/internal/state", method="GET")
        bank_code, balances = participant_call(BANK_URL, "/internal/state", method="GET")
        if wh_code != 200 or bank_code != 200:
            raise HTTPException(status_code=503, detail={"error": "service_unavailable"})
    except requests.RequestException as exc:
        raise HTTPException(status_code=503, detail={"error": "service_unavailable"}) from exc
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status, COUNT(*) AS n FROM orders GROUP BY status")
            rows = cur.fetchall()
        counts = {"CONFIRMED": 0, "FAILED": 0, "PENDING": 0}
        for row in rows:
            counts[row["status"]] = row["n"]
        return {"stock": stock, "balances": balances, "orders": counts}
    finally:
        conn.close()


@app.post("/admin/reset")
def admin_reset() -> dict[str, str]:
    try:
        for base in (WAREHOUSE_URL, BANK_URL):
            code, data = participant_call(base, "/internal/reset", {})
            if code != 200:
                raise HTTPException(status_code=503, detail={"error": "service_unavailable", "detail": data})
        conn = connect()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM tx_log")
                cur.execute("DELETE FROM orders")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {"status": "ok"}
    except requests.RequestException as exc:
        raise HTTPException(status_code=503, detail={"error": "service_unavailable"}) from exc


@app.get("/admin/tx-log")
def tx_log() -> list[dict[str, Any]]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tx_id,order_id,decision,warehouse_vote,bank_vote,warehouse_acked,bank_acked,"
                "failure_reason,created_at,updated_at FROM tx_log ORDER BY created_at DESC LIMIT 100"
            )
            return cur.fetchall()
    finally:
        conn.close()


@app.get("/admin/participants")
def participant_transactions() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, base in (("warehouse", WAREHOUSE_URL), ("bank", BANK_URL)):
        try:
            code, data = participant_call(base, "/internal/transactions?state=PREPARED", method="GET")
            result[name] = data if code == 200 else {"error": f"http_{code}"}
        except requests.RequestException:
            result[name] = {"error": "service_unavailable"}
    return result


