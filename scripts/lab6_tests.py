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
import subprocess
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


def _walk_dicts(value: Any):
    """Yield dictionaries from a nested JSON response."""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _truthy_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "acked"}
    return False


def _tx_record(body: Any) -> dict[str, Any] | None:
    """Find the most recent-looking tx-log record in several possible API shapes."""
    records = []
    for item in _walk_dicts(body):
        keys = {str(k).lower() for k in item}
        if "decision" in keys or {"warehouse_acked", "bank_acked"}.intersection(keys):
            records.append(item)
    return records[-1] if records else None


def _decision(record: dict[str, Any] | None) -> str | None:
    if not record:
        return None
    value = record.get("decision")
    return str(value).upper() if value is not None else None


def get_admin_json(shop_url: str, endpoint: str, timeout: float = 5.0) -> tuple[int, Any]:
    status, body, _ = http_json("GET", f"{shop_url.rstrip('/')}{endpoint}", timeout=timeout)
    return status, body


def _participant_state(body: Any, participant: str) -> tuple[bool, bool, Any]:
    """Return (record_exists, explicitly_prepared, raw participant payload)."""
    if not isinstance(body, dict):
        return False, False, None
    data = body.get(participant)
    exists = bool(data)
    states = []
    for record in _walk_dicts(data):
        for key in ("state", "status", "tx_state"):
            value = record.get(key)
            if value is not None:
                states.append(str(value).upper())
    if isinstance(data, list) and data and not states:
        for item in data:
            if isinstance(item, str):
                states.append(item.upper())
    explicitly_prepared = "PREPARED" in states
    # If the endpoint exposes explicit states, require PREPARED. If it only
    # exposes the participant's transaction records, report presence separately.
    has_explicit_state = bool(states)
    return exists, explicitly_prepared if has_explicit_state else False, data


def wait_for_participants(args: argparse.Namespace, timeout: float) -> dict[str, Any]:
    """Wait until both participant APIs explicitly report PREPARED."""
    deadline = time.monotonic() + timeout
    last_body: Any = None
    while time.monotonic() < deadline:
        status, body = get_admin_json(args.shop_url, "/admin/participants", timeout=5.0)
        last_body = body
        if status == 200:
            w_exists, w_prepared, _ = _participant_state(body, "warehouse")
            b_exists, b_prepared, _ = _participant_state(body, "bank")
            if w_exists and b_exists and w_prepared and b_prepared:
                return {
                    "http_status": status,
                    "body": body,
                    "warehouse_prepared_explicitly": True,
                    "bank_prepared_explicitly": True,
                    "prepared_state_exposed": True,
                }
        time.sleep(0.5)
    raise RuntimeError(
        "Timed out waiting for BOTH participants to explicitly report state=PREPARED in "
        "/admin/participants. This test will not treat mere record presence as proof of PREPARED. "
        f"Last response: {json.dumps(last_body, ensure_ascii=False)[:2500]}"
    )


def wait_for_tx(args: argparse.Namespace, predicate, timeout: float, description: str) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        status, body = get_admin_json(args.shop_url, "/admin/tx-log", timeout=5.0)
        record = _tx_record(body) if status == 200 else None
        last = {"http_status": status, "body": body, "record": record}
        if record and predicate(record):
            return last
        time.sleep(1.0)
    raise RuntimeError(f"Timed out waiting for {description}. Last tx-log response: {json.dumps(last, ensure_ascii=False)[:2500]}")


def _wait_health(url: str, should_be_up: bool, timeout: float = 90.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, _, _ = http_json("GET", f"{url.rstrip('/')}/health", timeout=3.0)
        is_up = status == 200
        if is_up == should_be_up:
            return True
        time.sleep(1.0)
    return False


def _wait_user_confirmed(message: str) -> None:
    try:
        input(message)
    except EOFError as exc:
        raise RuntimeError("Interactive confirmation is required for this failure-injection scenario.") from exc


def _save_scenario(args: argparse.Namespace, scenario: str, data: dict[str, Any]) -> str:
    slug = utc_now_slug()
    path = os.path.join(args.results_dir, f"scenario_{scenario.replace('.', '_')}_{slug}.json")
    data.update({"scenario": scenario, "timestamp_utc": slug, "shop_url": args.shop_url})
    save_json(path, data)
    print(f"Saved results: {path}")
    return path


def _print_state_and_summary(args: argparse.Namespace) -> tuple[dict[str, Any], dict[str, Any]]:
    state_res = get_state(args.shop_url, timeout=args.timeout)
    summary = summarize_state(state_res)
    print("=== GET /state ===")
    print(json.dumps(state_res, indent=2, ensure_ascii=False))
    print("=== SUMMARY ===")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return state_res, summary


def cmd_2_1(args: argparse.Namespace) -> None:
    """Normal 2PC: first purchase COMMIT, second purchase ABORTs on low balance."""
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    first = post_order(args.shop_url, "u1", "p1", 1, timeout=args.timeout)
    print("=== 2.1 First order (expected 201 CONFIRMED / COMMIT) ===")
    print(json.dumps(first, indent=2, ensure_ascii=False))

    second = post_order(args.shop_url, "u1", "p1", 1, timeout=args.timeout)
    print("=== 2.1 Second order (expected 402 insufficient_funds / ABORT) ===")
    print(json.dumps(second, indent=2, ensure_ascii=False))

    state_res, summary = _print_state_and_summary(args)
    checks = {
        "first_order_committed": first["http_status"] == 201 and first["order_status"] == "CONFIRMED",
        "second_order_aborted_for_insufficient_funds": second["http_status"] == 402 and second["error"] == "insufficient_funds",
        "one_confirmed_one_failed": summary.get("confirmed") == 1 and summary.get("failed") == 1,
        "no_pending": summary.get("pending") == 0,
        "stock_decremented_once": summary.get("stock_p1") == 9,
        "u1_balance_500": isinstance(state_res.get("body"), dict)
        and state_res["body"].get("balances", {}).get("u1") == 500,
    }
    print("=== ASSERTIONS ===")
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    _save_scenario(args, "2.1", {"reset": reset_info, "first_order": first, "second_order": second,
                                  "state": state_res, "summary": summary, "checks": checks,
                                  "passed": all(checks.values())})
    if not all(checks.values()):
        raise RuntimeError("Scenario 2.1 did not meet all expected assertions.")


def cmd_2_2(args: argparse.Namespace) -> None:
    """Autonomous Bank-outage test: verify ABORT and wait for Bank recovery."""
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    bank_url = args.bank_url.strip() if args.bank_url else ""
    if not bank_url:
        raise RuntimeError(
            "BANK_URL is required for scenario 2.2. Load /etc/lab6-shop.env or pass --bank-url."
        )

    print("\nSCENARIO 2.2: verifying Bank is stopped before POST /orders...")
    if not _wait_health(bank_url, should_be_up=False, timeout=8.0):
        raise RuntimeError(
            "Bank is still healthy. Run this test through run_lab6.ps1 2.2, "
            "which stops Bank before the order request."
        )

    order_res = post_order(args.shop_url, args.user, args.product, args.qty, timeout=args.timeout)
    print("=== 2.2 POST /orders while Bank is stopped (expected HTTP 503 / ABORT) ===")
    print(json.dumps(order_res, indent=2, ensure_ascii=False))

    # The local PowerShell orchestrator starts Bank after observing the durable
    # ABORT in Shop's tx_log. Wait here so final state is read only after recovery.
    print("Waiting for the orchestrator to restore Bank...")
    bank_recovered = _wait_health(bank_url, should_be_up=True, timeout=args.timeout)
    abort_delivery = None
    if bank_recovered:
        abort_delivery = wait_for_tx(
            args,
            lambda record: _decision(record) == "ABORT"
            and _truthy_flag(record.get("warehouse_acked")),
            timeout=args.timeout,
            description="ABORT delivered to Warehouse and reservation released",
        )
        state_res, summary = _print_state_and_summary(args)
    else:
        state_res = {"http_status": 0, "body": {"error": "bank_not_recovered"}}
        summary = {
            "state_parse": "unavailable",
            "stock_p1": None,
            "confirmed": None,
            "failed": None,
            "pending": None,
        }
        print("ERROR: Bank did not recover before timeout; final state cannot be verified.")

    checks = {
        "bank_was_unavailable_before_order": True,
        "request_failed_with_service_unavailable": (
            order_res.get("http_status") == 503
            and order_res.get("error") == "service_unavailable"
        ),
        "bank_recovered": bank_recovered,
        "warehouse_acknowledged_abort": abort_delivery is not None,
        "no_confirmed_orders": summary.get("confirmed") == 0,
        "one_failed_order": summary.get("failed") == 1,
        "no_pending_orders": summary.get("pending") == 0,
        "stock_not_decremented": summary.get("stock_p1") == 10,
        "user_balance_unchanged": (
            isinstance(state_res.get("body"), dict)
            and state_res["body"].get("balances", {}).get(args.user) == 1500
        ),
    }
    print("=== ASSERTIONS ===")
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    _save_scenario(
        args,
        "2.2",
        {
            "reset": reset_info,
            "order": order_res,
            "abort_delivery": abort_delivery,
            "state": state_res,
            "summary": summary,
            "checks": checks,
            "passed": all(checks.values()),
            "bank_url_checked": True,
        },
    )
    if not all(checks.values()):
        raise RuntimeError("Scenario 2.2 did not meet all expected ABORT/recovery assertions.")


def cmd_2_3(args: argparse.Namespace) -> None:
    """Autonomous coordinator-crash test; scenario_2_3.sh manages DECISION_DELAY."""
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None

    # The shell wrapper temporarily sets DECISION_DELAY=30, restarts Shop, and
    # restores the original value in an EXIT trap. No operator confirmation is needed.
    try:
        restart_policy = subprocess.run(
            ["sudo", "-n", "systemctl", "show", args.shop_service, "--property=Restart", "--value"],
            check=True, capture_output=True, text=True, timeout=10,
        ).stdout.strip().lower()
    except Exception as exc:
        raise RuntimeError(
            f"Cannot inspect systemd service {args.shop_service!r} with passwordless sudo: {exc}"
        ) from exc
    if restart_policy != "always":
        raise RuntimeError(
            f"{args.shop_service} Restart policy is {restart_policy!r}, expected 'always'."
        )

    print("\nSCENARIO 2.3: DECISION_DELAY is managed automatically by scenario_2_3.sh.")
    future_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = future_pool.submit(
        post_order, args.shop_url, args.user, args.product, args.qty, args.timeout
    )

    participants = wait_for_participants(args, timeout=args.decision_timeout)
    print("=== Participants observed before killing Shop ===")
    print(json.dumps(participants, indent=2, ensure_ascii=False))

    tx_status, tx_body = get_admin_json(args.shop_url, "/admin/tx-log", timeout=5.0)
    tx_record = _tx_record(tx_body) if tx_status == 200 else None
    if tx_record and _decision(tx_record) in {"COMMIT", "ABORT"}:
        future_pool.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError(
            f"Shop already decided {_decision(tx_record)}; DECISION_DELAY was too short."
        )

    print(f"Sending SIGKILL to systemd service {args.shop_service} ...")
    try:
        subprocess.run(
            ["sudo", "-n", "systemctl", "kill", "--signal=SIGKILL", args.shop_service],
            check=True, capture_output=True, text=True, timeout=10,
        )
    except Exception as exc:
        future_pool.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError(f"Could not SIGKILL {args.shop_service}: {exc}") from exc

    if not _wait_health(args.shop_url, should_be_up=True, timeout=90.0):
        future_pool.shutdown(wait=False, cancel_futures=True)
        raise RuntimeError(
            "Shop did not return to HTTP 200 on /health. Check systemctl status shop."
        )

    recovered = wait_for_tx(
        args,
        lambda record: _decision(record) == "ABORT"
        and _truthy_flag(record.get("warehouse_acked"))
        and _truthy_flag(record.get("bank_acked")),
        timeout=args.decision_timeout,
        description="Recovery ABORT delivered and ACKed by both participants",
    )
    try:
        order_res = future.result(timeout=args.timeout + 10)
    except Exception as exc:
        order_res = {"client_exception": str(exc)}
    finally:
        future_pool.shutdown(wait=False, cancel_futures=True)

    state_res, summary = _print_state_and_summary(args)
    checks = {
        "recovery_recorded_abort": _decision(recovered.get("record")) == "ABORT",
        "warehouse_acknowledged_abort": _truthy_flag(recovered["record"].get("warehouse_acked")),
        "bank_acknowledged_abort": _truthy_flag(recovered["record"].get("bank_acked")),
        "no_confirmed_orders": summary.get("confirmed") == 0,
        "one_failed_order": summary.get("failed") == 1,
        "no_pending_orders": summary.get("pending") == 0,
        "stock_restored": summary.get("stock_p1") == 10,
        "user_balance_restored": (
            isinstance(state_res.get("body"), dict)
            and state_res["body"].get("balances", {}).get(args.user) == 1500
        ),
    }
    print("=== ORDER CLIENT RESULT (connection loss during SIGKILL is expected) ===")
    print(json.dumps(order_res, indent=2, ensure_ascii=False))
    print("=== RECOVERY TX-LOG ===")
    print(json.dumps(recovered, indent=2, ensure_ascii=False))
    print("=== ASSERTIONS ===")
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    _save_scenario(
        args,
        "2.3",
        {
            "reset": reset_info,
            "order_client": order_res,
            "participants_before_kill": participants,
            "recovered_tx": recovered,
            "state": state_res,
            "summary": summary,
            "checks": checks,
            "passed": all(checks.values()),
            "shop_service": args.shop_service,
        },
    )
    if not all(checks.values()):
        raise RuntimeError("Scenario 2.3 did not meet all recovery assertions.")


def cmd_2_4(args: argparse.Namespace) -> None:
    """Autonomous COMMIT-redelivery test; PowerShell controls the Bank outage."""
    reset_info = do_reset_or_exit(args.shop_url, args.timeout) if not args.no_reset else None
    bank_url = args.bank_url.strip() if args.bank_url else ""
    if not bank_url:
        raise RuntimeError(
            "BANK_URL is required for scenario 2.4. Load /etc/lab6-shop.env or pass --bank-url."
        )
    if not _wait_health(bank_url, should_be_up=True, timeout=10.0):
        raise RuntimeError("Bank must be healthy before scenario 2.4 starts.")

    future_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = future_pool.submit(
        post_order, args.shop_url, args.user, args.product, args.qty, args.timeout
    )
    bank_stopped = False

    try:
        participants = wait_for_participants(args, timeout=args.decision_timeout)
        print("=== Participants observed in PREPARED ===")
        print(json.dumps(participants, indent=2, ensure_ascii=False))

        # run_lab6.ps1 stops Bank as soon as both participants are PREPARED.
        print("Waiting for run_lab6.ps1 to stop Bank...")
        if not _wait_health(bank_url, should_be_up=False, timeout=args.decision_timeout):
            raise RuntimeError(
                "Bank did not become unavailable during the PREPARED/DECISION_DELAY window."
            )
        bank_stopped = True

        partial = wait_for_tx(
            args,
            lambda record: _decision(record) == "COMMIT"
            and _truthy_flag(record.get("warehouse_acked"))
            and not _truthy_flag(record.get("bank_acked")),
            timeout=args.decision_timeout,
            description="durable COMMIT with Warehouse ACK and Bank not yet ACKed",
        )
        print("=== Durable COMMIT with one missing ACK ===")
        print(json.dumps(partial, indent=2, ensure_ascii=False))

        # PowerShell starts Bank after seeing this durable partial-ACK state.
        print("Waiting for run_lab6.ps1 to restore Bank...")
        if not _wait_health(bank_url, should_be_up=True, timeout=args.decision_timeout):
            raise RuntimeError("Bank did not recover within the configured timeout.")
        bank_stopped = False

        completed = wait_for_tx(
            args,
            lambda record: _decision(record) == "COMMIT"
            and _truthy_flag(record.get("warehouse_acked"))
            and _truthy_flag(record.get("bank_acked")),
            timeout=args.decision_timeout,
            description="both Warehouse and Bank ACKs after Bank recovery",
        )
        order_res = future.result(timeout=args.timeout + 10)
    finally:
        if bank_stopped:
            print(
                "CRITICAL: Bank is still stopped. run_lab6.ps1 must execute its cleanup/start command."
            )
        future_pool.shutdown(wait=False, cancel_futures=True)

    state_res, summary = _print_state_and_summary(args)
    checks = {
        "commit_persisted_before_bank_recovery": _decision(partial.get("record")) == "COMMIT",
        "warehouse_acknowledged_before_bank_recovery": _truthy_flag(
            partial["record"].get("warehouse_acked")
        ),
        "bank_not_acked_before_recovery": not _truthy_flag(
            partial["record"].get("bank_acked")
        ),
        "both_participants_acked_after_recovery": (
            _truthy_flag(completed["record"].get("warehouse_acked"))
            and _truthy_flag(completed["record"].get("bank_acked"))
        ),
        "order_confirmed": (
            order_res.get("http_status") == 201
            and order_res.get("order_status") == "CONFIRMED"
        ),
        "one_confirmed_no_failed_or_pending": (
            summary.get("confirmed") == 1
            and summary.get("failed") == 0
            and summary.get("pending") == 0
        ),
        "stock_decremented_once": summary.get("stock_p1") == 9,
        "user_balance_decremented_once": (
            isinstance(state_res.get("body"), dict)
            and state_res["body"].get("balances", {}).get(args.user) == 500
        ),
    }
    print("=== ORDER RESULT ===")
    print(json.dumps(order_res, indent=2, ensure_ascii=False))
    print("=== FINAL TX-LOG ===")
    print(json.dumps(completed, indent=2, ensure_ascii=False))
    print("=== ASSERTIONS ===")
    print(json.dumps(checks, indent=2, ensure_ascii=False))
    _save_scenario(
        args,
        "2.4",
        {
            "reset": reset_info,
            "participants_before_bank_stop": participants,
            "partial_commit": partial,
            "completed_commit": completed,
            "order": order_res,
            "state": state_res,
            "summary": summary,
            "checks": checks,
            "passed": all(checks.values()),
            "bank_url_checked": True,
        },
    )
    if not all(checks.values()):
        raise RuntimeError("Scenario 2.4 did not meet all COMMIT-redelivery assertions.")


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


def cmd_single_order(args: argparse.Namespace, scenario_name: str) -> None:
    """
    Execute one order for scenario 2.5.
    u10 is expected to buy the last item.
    u11 is expected to receive out_of_stock.
    This command must NOT reset the database.
    """
    order_res = post_order(
        args.shop_url,
        args.user,
        args.product,
        args.qty,
        timeout=args.timeout,
    )

    print(f"=== SCENARIO {scenario_name}: single order ===")
    print(json.dumps(order_res, indent=2, ensure_ascii=False))

    if scenario_name == "2.5-u10":
        checks = {
            "u10_order_confirmed": (
                order_res["http_status"] == 201
                and order_res["order_status"] == "CONFIRMED"
            ),
        }
    elif scenario_name == "2.5-u11":
        checks = {
            "u11_rejected_out_of_stock": (
                order_res["http_status"] == 409
                and order_res["error"] == "out_of_stock"
            ),
        }
    else:
        checks = {"unknown_scenario": False}

    state_res = None
    summary = None

    if not args.skip_state:
        state_res = get_state(args.shop_url, timeout=args.timeout)
        summary = summarize_state(state_res)

        print("=== GET /state ===")
        print(json.dumps(state_res, indent=2, ensure_ascii=False))

        print("=== SUMMARY ===")
        print(json.dumps(summary, indent=2, ensure_ascii=False))

    print("=== ASSERTIONS ===")
    print(json.dumps(checks, indent=2, ensure_ascii=False))

    slug = utc_now_slug()
    safe_scenario = scenario_name.replace(".", "_")
    json_path = os.path.join(
        args.results_dir,
        f"scenario_{safe_scenario}_{slug}.json",
    )

    payload = {
        "scenario": scenario_name,
        "timestamp_utc": slug,
        "shop_url": args.shop_url,
        "order": order_res,
        "state": state_res,
        "summary": summary,
        "checks": checks,
        "passed": all(checks.values()),
    }

    save_json(json_path, payload)
    print(f"Saved results: {json_path}")

    if not all(checks.values()):
        raise RuntimeError(
            f"Scenario {scenario_name} did not meet expected assertions."
        )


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

    p_2_2 = sub.add_parser("2.2", help="Scenario 2.2: verify ABORT during an orchestrated Bank outage")
    p_2_2.add_argument("--user", default="u1")
    p_2_2.add_argument("--product", default="p1")
    p_2_2.add_argument("--qty", type=int, default=1)
    p_2_2.add_argument("--bank-url", default=os.environ.get("BANK_URL", ""), help="Optional Bank base URL for /health verification")
    p_2_2.add_argument("--no-reset", action="store_true")
    p_2_2.set_defaults(func=cmd_2_2)

    p_2_3 = sub.add_parser("2.3", help="Scenario 2.3: automatically SIGKILL Shop during PREPARED and verify recovery ABORT")
    p_2_3.add_argument("--user", default="u1")
    p_2_3.add_argument("--product", default="p1")
    p_2_3.add_argument("--qty", type=int, default=1)
    p_2_3.add_argument("--shop-service", default=os.environ.get("SHOP_SYSTEMD_SERVICE", "shop.service"))
    p_2_3.add_argument("--decision-timeout", type=float, default=210.0)
    p_2_3.add_argument("--no-reset", action="store_true")
    p_2_3.set_defaults(func=cmd_2_3)

    p_2_4 = sub.add_parser("2.4", help="Scenario 2.4: verify automatic COMMIT redelivery across a Bank outage")
    p_2_4.add_argument("--user", default="u1")
    p_2_4.add_argument("--product", default="p1")
    p_2_4.add_argument("--qty", type=int, default=1)
    p_2_4.add_argument("--bank-url", default=os.environ.get("BANK_URL", ""), help="Optional Bank base URL for /health verification")
    p_2_4.add_argument("--decision-timeout", type=float, default=240.0)
    p_2_4.add_argument("--no-reset", action="store_true")
    p_2_4.set_defaults(func=cmd_2_4)

    for scen_id, default_user in [("2.5-u10", "u10"), ("2.5-u11", "u11")]:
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
