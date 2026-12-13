#!/usr/bin/env python3
"""
Unified test runner for Lab 6 scenarios 1.1..1.3 (Level 1) and 2.1..2.6 (Level 2 / 2PC).
Uses only Python standard library.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime as dt
import json
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any


def utc_now_slug() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 90.0,
) -> tuple[int, Any, float]:
    t0 = time.monotonic()
    data_bytes = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data_bytes = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url=url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed = time.monotonic() - t0
            try:
                parsed = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed = {"raw_text": raw}
            return int(resp.status), parsed, elapsed
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        elapsed = time.monotonic() - t0
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = {"raw_text": raw}
        return int(exc.code), parsed, elapsed
    except Exception as exc:
        elapsed = time.monotonic() - t0
        return 0, {"error": "client_exception", "detail": str(exc)}, elapsed


def post_order(shop_url: str, user: str, product: str = "p1", qty: int = 1, timeout: float = 90.0) -> dict[str, Any]:
    status, body, elapsed = http_json(
        "POST",
        f"{shop_url.rstrip('/')}/orders",
        {"user": user, "product": product, "qty": qty},
        timeout=timeout,
    )
    order_id = body.get("order_id") if isinstance(body, dict) else None
    order_status = body.get("status") if isinstance(body, dict) else None
    error_code = body.get("error") if isinstance(body, dict) else None
    return {
        "user": user,
        "product": product,
        "qty": qty,
        "http_status": status,
        "order_id": order_id,
        "order_status": order_status,
        "error": error_code,
        "body": body,
        "elapsed_seconds": round(elapsed, 4),
    }


def get_state(shop_url: str, timeout: float = 90.0) -> dict[str, Any]:
    status, body, elapsed = http_json("GET", f"{shop_url.rstrip('/')}/state", timeout=timeout)
    return {
        "http_status": status,
        "body": body,
        "elapsed_seconds": round(elapsed, 4),
    }


def get_tx(base_url: str, tx_id: str, timeout: float = 30.0) -> dict[str, Any]:
    status, body, elapsed = http_json("GET", f"{base_url.rstrip('/')}/tx/{tx_id}", timeout=timeout)
    return {
        "url": f"{base_url.rstrip('/')}/tx/{tx_id}",
        "http_status": status,
        "body": body,
        "elapsed_seconds": round(elapsed, 4),
    }


def reset_all(shop_url: str, timeout: float = 90.0) -> dict[str, Any]:
    status, body, elapsed = http_json("POST", f"{shop_url.rstrip('/')}/admin/reset", {}, timeout=timeout)
    return {
        "http_status": status,
        "body": body,
        "elapsed_seconds": round(elapsed, 4),
    }


def summarize_state(state_resp: dict[str, Any]) -> dict[str, Any]:
    body = state_resp.get("body")
    if not isinstance(body, dict):
        return {"state_parse": "non_dict_body", "raw": body}

    stock = body.get("stock") if isinstance(body.get("stock"), dict) else {}
    balances = body.get("balances") if isinstance(body.get("balances"), dict) else {}
    orders = body.get("orders") if isinstance(body.get("orders"), dict) else {}

    neg_balances = {k: v for k, v in balances.items() if isinstance(v, (int, float)) and v < 0}
    total_spent = 0.0
    for k, v in balances.items():
        if k.startswith("u") and isinstance(v, (int, float)):
            diff = 1500.0 - float(v)
            if diff > 0:
                total_spent += diff

    return {
        "state_parse": "ok",
        "stock": stock,
        "stock_p1": stock.get("p1"),
        "negative_balances": neg_balances,
        "total_spent_from_u_accounts": round(total_spent, 2),
        "confirmed": orders.get("CONFIRMED", 0),
        "failed": orders.get("FAILED", 0),
        "pending": orders.get("PENDING", 0),
    }


def save_json(path: str, data: Any) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return path


def save_csv(path: str, rows: list[dict[str, Any]]) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fieldnames = [
        "user",
        "product",
        "qty",
        "http_status",
        "order_status",
        "error",
        "order_id",
        "elapsed_seconds",
    ]
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k) for k in fieldnames})
    return path


def run_concurrent_orders(shop_url: str, users: list[str], timeout: float = 90.0) -> list[dict[str, Any]]:
    n = len(users)
    barrier = threading.Barrier(n)
    lock = threading.Lock()
    results: list[dict[str, Any]] = []

    def worker(u: str) -> None:
        barrier.wait()
        res = post_order(shop_url, u, "p1", 1, timeout=timeout)
        with lock:
            results.append(res)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, n)) as pool:
        futures = [pool.submit(worker, u) for u in users]
        for fut in futures:
            fut.result()

    return results


def do_reset_or_exit(shop_url: str, timeout: float) -> dict[str, Any]:
    print(f"Resetting all services via {shop_url}/admin/reset ...")
    r = reset_all(shop_url, timeout=timeout)
    print(json.dumps(r, indent=2, ensure_ascii=False))
    if r["http_status"] != 200:
        print("ERROR: /admin/reset did not return HTTP 200. Aborting scenario.", file=sys.stderr)
        sys.exit(2)
    return r


def cmd_reset(args: argparse.Namespace) -> None:
    do_reset_or_exit(args.shop_url, args.timeout)


def cmd_state(args: argparse.Namespace) -> None:
    st = get_state(args.shop_url, timeout=args.timeout)
    print("=== GET /state ===")
    print(json.dumps(st, indent=2, ensure_ascii=False))
    print("=== SUMMARY ===")
    print(json.dumps(summarize_state(st), indent=2, ensure_ascii=False))


def cmd_tx(args: argparse.Namespace) -> None:
    out: dict[str, Any] = {"tx_id": args.tx_id}
    if args.warehouse_url:
        out["warehouse"] = get_tx(args.warehouse_url, args.tx_id, timeout=args.timeout)
    if args.bank_url:
        out["bank"] = get_tx(args.bank_url, args.tx_id, timeout=args.timeout)
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_1_1(args: argparse.Namespace) -> None:
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    order_res = post_order(args.shop_url, "u1", "p1", 1, timeout=args.timeout)
    print("=== POST /orders (u1) ===")
    print(json.dumps(order_res, indent=2, ensure_ascii=False))

    state_res = get_state(args.shop_url, timeout=args.timeout)
    print("=== GET /state ===")
    print(json.dumps(state_res, indent=2, ensure_ascii=False))

    summary = summarize_state(state_res)
    print("=== SUMMARY ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    payload = {
        "scenario": "1.1",
        "timestamp_utc": utc_now_slug(),
        "shop_url": args.shop_url,
        "reset": reset_info,
        "order": order_res,
        "state": state_res,
        "summary": summary,
    }
    json_path = os.path.join(args.results_dir, f"scenario_1_1_{utc_now_slug()}.json")
    save_json(json_path, payload)
    print(f"Saved results: {json_path}")


def run_20_concurrent(args: argparse.Namespace, scenario_name: str, label: str | None = None) -> None:
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    users = [f"u{i}" for i in range(1, 21)]
    t_start = time.monotonic()
    rows = run_concurrent_orders(args.shop_url, users, timeout=args.timeout)
    total_wall = round(time.monotonic() - t_start, 4)

    state_res = get_state(args.shop_url, timeout=args.timeout)
    summary = summarize_state(state_res)

    status_counts: dict[str, int] = {}
    order_status_counts: dict[str, int] = {}
    latencies: list[float] = []
    for r in rows:
        sc = str(r["http_status"])
        status_counts[sc] = status_counts.get(sc, 0) + 1
        os_val = str(r.get("order_status") or r.get("error") or "unknown")
        order_status_counts[os_val] = order_status_counts.get(os_val, 0) + 1
        if isinstance(r.get("elapsed_seconds"), (int, float)):
            latencies.append(float(r["elapsed_seconds"]))

    avg_lat = round(statistics.mean(latencies), 4) if latencies else 0.0
    min_lat = round(min(latencies), 4) if latencies else 0.0
    max_lat = round(max(latencies), 4) if latencies else 0.0

    metrics = {
        "total_requests": len(rows),
        "wall_seconds": total_wall,
        "avg_request_seconds": avg_lat,
        "min_request_seconds": min_lat,
        "max_request_seconds": max_lat,
        "http_status_counts": status_counts,
        "outcome_counts": order_status_counts,
    }

    print(f"=== SCENARIO {scenario_name} ({label or 'default'}) METRICS ===")
    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    print("=== GET /state ===")
    print(json.dumps(state_res, indent=2, ensure_ascii=False))
    print("=== SUMMARY ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    slug = utc_now_slug()
    suffix = f"_{label}" if label else ""
    safe_scen = scenario_name.replace(".", "_")
    json_path = os.path.join(args.results_dir, f"scenario_{safe_scen}{suffix}_{slug}.json")
    csv_path = os.path.join(args.results_dir, f"scenario_{safe_scen}{suffix}_{slug}.csv")

    payload = {
        "scenario": scenario_name,
        "label": label,
        "timestamp_utc": slug,
        "shop_url": args.shop_url,
        "reset": reset_info,
        "metrics": metrics,
        "requests": rows,
        "state": state_res,
        "summary": summary,
    }
    save_json(json_path, payload)
    save_csv(csv_path, rows)
    print(f"Saved JSON: {json_path}")
    print(f"Saved CSV:  {csv_path}")


def cmd_1_2(args: argparse.Namespace) -> None:
    run_20_concurrent(args, "1.2", label=args.label)


def cmd_1_3(args: argparse.Namespace) -> None:
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    rows = run_concurrent_orders(args.shop_url, ["u1", "u1"], timeout=args.timeout)
    print("=== POST /orders (2x u1 concurrent) ===")
    print(json.dumps(rows, indent=2, ensure_ascii=False))

    state_res = get_state(args.shop_url, timeout=args.timeout)
    print("=== GET /state ===")
    print(json.dumps(state_res, indent=2, ensure_ascii=False))

    summary = summarize_state(state_res)
    print("=== SUMMARY ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    slug = utc_now_slug()
    json_path = os.path.join(args.results_dir, f"scenario_1_3_{slug}.json")
    save_json(
        json_path,
        {
            "scenario": "1.3",
            "timestamp_utc": slug,
            "shop_url": args.shop_url,
            "reset": reset_info,
            "requests": rows,
            "state": state_res,
            "summary": summary,
        },
    )
    print(f"Saved results: {json_path}")


def cmd_2_1(args: argparse.Namespace) -> None:
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    first = post_order(args.shop_url, "u1", "p1", 1, timeout=args.timeout)
    print("=== 2.1 First order (u1 - expected 201 CONFIRMED) ===")
    print(json.dumps(first, indent=2, ensure_ascii=False))

    second = post_order(args.shop_url, "u1", "p1", 1, timeout=args.timeout)
    print("=== 2.1 Second order (u1 - expected 402 insufficient_funds / ABORT) ===")
    print(json.dumps(second, indent=2, ensure_ascii=False))

    state_res = get_state(args.shop_url, timeout=args.timeout)
    print("=== GET /state ===")
    print(json.dumps(state_res, indent=2, ensure_ascii=False))

    summary = summarize_state(state_res)
    print("=== SUMMARY ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    slug = utc_now_slug()
    json_path = os.path.join(args.results_dir, f"scenario_2_1_{slug}.json")
    save_json(
        json_path,
        {
            "scenario": "2.1",
            "timestamp_utc": slug,
            "shop_url": args.shop_url,
            "reset": reset_info,
            "first_order": first,
            "second_order": second,
            "state": state_res,
            "summary": summary,
        },
    )
    print(f"Saved results: {json_path}")


def cmd_single_order(args: argparse.Namespace, scenario_name: str) -> None:
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    order_res = post_order(args.shop_url, args.user, args.product, args.qty, timeout=args.timeout)
    print(f"=== SCENARIO {scenario_name} POST /orders ({args.user}) ===")
    print(json.dumps(order_res, indent=2, ensure_ascii=False))

    state_res = None
    summary = None
    if not args.skip_state:
        state_res = get_state(args.shop_url, timeout=args.timeout)
        print("=== GET /state ===")
        print(json.dumps(state_res, indent=2, ensure_ascii=False))
        summary = summarize_state(state_res)
        print("=== SUMMARY ===")
        print(json.dumps(summary, indent=2, ensure_ascii=False))

    slug = utc_now_slug()
    safe_scen = scenario_name.replace(".", "_")
    json_path = os.path.join(args.results_dir, f"scenario_{safe_scen}_{slug}.json")
    save_json(
        json_path,
        {
            "scenario": scenario_name,
            "timestamp_utc": slug,
            "shop_url": args.shop_url,
            "reset": reset_info,
            "order": order_res,
            "state": state_res,
            "summary": summary,
        },
    )
    print(f"Saved results: {json_path}")


def cmd_2_5_prep(args: argparse.Namespace) -> None:
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    users = [f"u{i}" for i in range(1, 10)]
    results = []
    for u in users:
        r = post_order(args.shop_url, u, "p1", 1, timeout=args.timeout)
        results.append(r)
        print(f"u1..u9 order ({u}): HTTP {r['http_status']} status={r['order_status']}")

    state_res = get_state(args.shop_url, timeout=args.timeout)
    summary = summarize_state(state_res)
    print("=== STATE AFTER u1..u9 (expected stock.p1 == 1) ===")
    print(json.dumps(state_res, indent=2, ensure_ascii=False))
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    slug = utc_now_slug()
    json_path = os.path.join(args.results_dir, f"scenario_2_5_prep_{slug}.json")
    save_json(
        json_path,
        {
            "scenario": "2.5_prep",
            "timestamp_utc": slug,
            "shop_url": args.shop_url,
            "reset": reset_info,
            "orders_u1_u9": results,
            "state": state_res,
            "summary": summary,
        },
    )
    print(f"Saved results: {json_path}")


def cmd_2_6(args: argparse.Namespace) -> None:
    run_20_concurrent(args, "2.6", label=args.label)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Lab 6 test runner (1.1..2.6)")
    parser.add_argument(
        "--shop-url",
        default=os.environ.get("SHOP_URL", "http://127.0.0.1:8080"),
        help="Base Shop URL (default: http://127.0.0.1:8080)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=float(os.environ.get("TEST_TIMEOUT", "120")),
        help="HTTP request timeout in seconds (default: 120)",
    )
    parser.add_argument(
        "--results-dir",
        default=os.environ.get("RESULTS_DIR", "results"),
        help="Directory for JSON/CSV outputs (default: results)",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("reset", help="Call POST /admin/reset").set_defaults(func=cmd_reset)
    sub.add_parser("state", help="Call GET /state and print summary").set_defaults(func=cmd_state)

    p_tx = sub.add_parser("tx", help="Query GET /tx/{tx_id} on Warehouse/Bank")
    p_tx.add_argument("tx_id")
    p_tx.add_argument("--warehouse-url", default=os.environ.get("WAREHOUSE_URL", ""))
    p_tx.add_argument("--bank-url", default=os.environ.get("BANK_URL", ""))
    p_tx.set_defaults(func=cmd_tx)

    p_1_1 = sub.add_parser("1.1", help="Scenario 1.1: single order for u1")
    p_1_1.add_argument("--no-reset", action="store_true")
    p_1_1.set_defaults(func=cmd_1_1)

    p_1_2 = sub.add_parser("1.2", help="Scenario 1.2: 20 concurrent buyers u1..u20")
    p_1_2.add_argument("label", nargs="?", default="atomic", help="e.g. naive or atomic")
    p_1_2.add_argument("--no-reset", action="store_true")
    p_1_2.set_defaults(func=cmd_1_2)

    p_1_3 = sub.add_parser("1.3", help="Scenario 1.3: two concurrent orders from u1")
    p_1_3.add_argument("--no-reset", action="store_true")
    p_1_3.set_defaults(func=cmd_1_3)

    p_2_1 = sub.add_parser("2.1", help="Scenario 2.1: two orders from u1 (YES->COMMIT, then NO->ABORT)")
    p_2_1.add_argument("--no-reset", action="store_true")
    p_2_1.set_defaults(func=cmd_2_1)

    for scen_id, default_user in [("2.2", "u1"), ("2.3", "u1"), ("2.4", "u1"), ("2.5-u10", "u10"), ("2.5-u11", "u11")]:
        p = sub.add_parser(scen_id, help=f"Single order helper for {scen_id}")
        p.add_argument("--user", default=default_user)
        p.add_argument("--product", default="p1")
        p.add_argument("--qty", type=int, default=1)
        p.add_argument("--no-reset", action="store_true")
        p.add_argument("--skip-state", action="store_true")
        p.set_defaults(func=lambda a, s=scen_id: cmd_single_order(a, s))

    p_2_5_prep = sub.add_parser("2.5-prep", help="Reset and execute u1..u9 sequentially so stock.p1 == 1")
    p_2_5_prep.add_argument("--no-reset", action="store_true")
    p_2_5_prep.set_defaults(func=cmd_2_5_prep)

    p_2_6 = sub.add_parser("2.6", help="Scenario 2.6: 20 concurrent buyers under 2PC")
    p_2_6.add_argument("label", nargs="?", default="2pc")
    p_2_6.add_argument("--no-reset", action="store_true")
    p_2_6.set_defaults(func=cmd_2_6)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
