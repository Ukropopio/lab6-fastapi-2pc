#!/usr/bin/env python3
"""Repeatable test runner for Lab 6 API scenarios 1.1, 1.2 and 1.3.

Uses only Python's standard library. Run from the Shop EC2 instance or any
machine that can reach the public Shop API.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

SHOP_URL = os.getenv("SHOP_URL", "http://127.0.0.1:8080").rstrip("/")
TIMEOUT = float(os.getenv("REQUEST_TIMEOUT", "90"))
RESULTS_DIR = Path(os.getenv("RESULTS_DIR", "results"))
PRODUCT = os.getenv("TEST_PRODUCT", "p1")
PRICE = int(os.getenv("TEST_PRICE", "1000"))
START_BALANCE = int(os.getenv("TEST_START_BALANCE", "1500"))


def api_request(path: str, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = Request(f"{SHOP_URL}{path}", data=data, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read().decode("utf-8", errors="replace")
            status = response.status
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    except (URLError, TimeoutError, OSError) as exc:
        return {
            "http_status": 0,
            "body": {"error": "connection_error", "detail": str(exc)},
            "elapsed_seconds": round(time.perf_counter() - started, 4),
        }
    try:
        body: Any = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        body = raw
    return {
        "http_status": status,
        "body": body,
        "elapsed_seconds": round(time.perf_counter() - started, 4),
    }


def require_reset() -> dict[str, Any]:
    print(f"Resetting all services via {SHOP_URL}/admin/reset ...", flush=True)
    result = api_request("/admin/reset", "POST", {})
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["http_status"] != 200:
        raise RuntimeError(
            "POST /admin/reset did not return HTTP 200. "
            "Check that the Shop implements the public reset endpoint and that it resets Shop, Warehouse and Bank."
        )
    if isinstance(result["body"], dict) and result["body"].get("status") not in (None, "ok"):
        raise RuntimeError(f"Unexpected reset response: {result['body']!r}")
    return result


def send_order(user: str, barrier: threading.Barrier | None = None) -> dict[str, Any]:
    if barrier is not None:
        try:
            barrier.wait(timeout=30)
        except threading.BrokenBarrierError:
            return {"user": user, "http_status": 0, "body": {"error": "barrier_failed"}, "elapsed_seconds": 0}
    result = api_request("/orders", "POST", {"user": user, "product": PRODUCT, "qty": 1})
    return {"user": user, **result}


def get_state() -> dict[str, Any]:
    result = api_request("/state")
    print("\n=== GET /state ===")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result["http_status"] != 200:
        print("WARNING: GET /state did not return HTTP 200.", file=sys.stderr)
    return result


def summarize_state(state_result: dict[str, Any]) -> dict[str, Any]:
    body = state_result.get("body")
    if not isinstance(body, dict):
        return {"state_parse": "unavailable"}
    stock = body.get("stock")
    balances = body.get("balances")
    orders = body.get("orders")
    summary: dict[str, Any] = {"state_parse": "ok"}
    if isinstance(stock, dict):
        summary["stock_p1"] = stock.get(PRODUCT)
    if isinstance(balances, dict):
        summary["negative_balances"] = {k: v for k, v in balances.items() if _to_number(v) is not None and _to_number(v) < 0}
        spent = 0
        for user, balance in balances.items():
            numeric = _to_number(balance)
            if numeric is not None and re.fullmatch(r"u\d+", str(user)):
                spent += START_BALANCE - numeric
        summary["total_spent_from_u_accounts"] = spent
    if isinstance(orders, dict):
        summary["confirmed"] = orders.get("CONFIRMED", 0)
        summary["failed"] = orders.get("FAILED", 0)
        summary["pending"] = orders.get("PENDING", 0)
    return summary


def _to_number(value: Any) -> int | float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def save_result(name: str, data: dict[str, Any]) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS_DIR / f"{name}_{stamp}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved results: {path}")
    return path


def scenario_1_1() -> None:
    require_reset()
    order = send_order("u1")
    print("\n=== POST /orders (u1) ===")
    print(json.dumps(order, ensure_ascii=False, indent=2))
    state = get_state()
    summary = summarize_state(state)
    print("\n=== SUMMARY ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    order_body = order.get("body") if isinstance(order.get("body"), dict) else {}
    order_id = order_body.get("order_id")
    if order["http_status"] == 201 and order_id:
        print(f"Order confirmed. order_id={order_id}")
    else:
        print("WARNING: the normal purchase was not confirmed. Inspect the response above.")
    save_result("scenario_1_1", {"order": order, "state": state, "summary": summary})


def scenario_1_2(label: str, count: int) -> None:
    require_reset()
    print(f"\nStarting {count} simultaneous purchases ({label}) ...", flush=True)
    barrier = threading.Barrier(count)
    with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(send_order, f"u{i}", barrier) for i in range(1, count + 1)]
        orders = [future.result() for future in concurrent.futures.as_completed(futures)]
    orders.sort(key=lambda item: int(item["user"][1:]))
    counts: dict[str, int] = {}
    for result in orders:
        key = str(result["http_status"])
        counts[key] = counts.get(key, 0) + 1
    print("\n=== INDIVIDUAL RESPONSES ===")
    for result in orders:
        print(f"{result['user']}: HTTP {result['http_status']} {json.dumps(result['body'], ensure_ascii=False)} "
              f"({result['elapsed_seconds']} s)")
    state = get_state()
    summary = summarize_state(state)
    print("\n=== RESULT COUNTS ===")
    print(json.dumps(counts, ensure_ascii=False, indent=2))
    print("\n=== STATE SUMMARY ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    confirmed_http = counts.get("201", 0)
    conflicts_http = counts.get("409", 0)
    avg_time = round(sum(x["elapsed_seconds"] for x in orders) / len(orders), 4) if orders else 0
    report = {
        "label": label,
        "requested_orders": count,
        "http_status_counts": counts,
        "http_201": confirmed_http,
        "http_409": conflicts_http,
        "average_request_seconds": avg_time,
        "orders": orders,
        "state": state,
        "summary": summary,
    }
    safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", label).strip("_") or "run"
    path = save_result(f"scenario_1_2_{safe_label}", report)
    csv_path = path.with_suffix(".csv")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["user", "http_status", "body", "elapsed_seconds"])
        writer.writeheader()
        for item in orders:
            writer.writerow({**item, "body": json.dumps(item["body"], ensure_ascii=False)})
    print(f"Saved per-request CSV: {csv_path}")
    print(f"HTTP 201: {confirmed_http}; HTTP 409: {conflicts_http}; average: {avg_time} s")


def scenario_1_3() -> None:
    require_reset()
    print("\nSending two simultaneous purchases for u1 ...", flush=True)
    barrier = threading.Barrier(2)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(send_order, "u1", barrier) for _ in range(2)]
        orders = [future.result() for future in concurrent.futures.as_completed(futures)]
    orders.sort(key=lambda item: item["http_status"])
    print("\n=== TWO ORDER RESPONSES ===")
    for index, result in enumerate(orders, 1):
        print(f"Request {index}: HTTP {result['http_status']} "
              f"{json.dumps(result['body'], ensure_ascii=False)} ({result['elapsed_seconds']} s)")
    state = get_state()
    summary = summarize_state(state)
    print("\n=== STATE SUMMARY ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    save_result("scenario_1_3", {"orders": orders, "state": state, "summary": summary})


def main() -> int:
    parser = argparse.ArgumentParser(description="Lab 6 Level 1 test scripts")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("reset", help="POST /admin/reset")
    sub.add_parser("state", help="GET /state")
    sub.add_parser("scenario-1-1", help="Normal purchase (resets first)")
    p12 = sub.add_parser("scenario-1-2", help="Concurrent sale (resets first)")
    p12.add_argument("--label", default="atomic", help="Result label, e.g. naive or atomic")
    p12.add_argument("--count", type=int, default=20)
    sub.add_parser("scenario-1-3", help="Two simultaneous orders from u1 (resets first)")
    args = parser.parse_args()
    try:
        if args.command == "reset":
            require_reset()
        elif args.command == "state":
            get_state()
        elif args.command == "scenario-1-1":
            scenario_1_1()
        elif args.command == "scenario-1-2":
            if args.count < 2 or args.count > 20:
                raise ValueError("--count must be between 2 and 20 for this lab")
            scenario_1_2(args.label, args.count)
        elif args.command == "scenario-1-3":
            scenario_1_3()
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
