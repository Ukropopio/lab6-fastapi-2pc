#!/usr/bin/env python3
"""Concurrent purchase test. Resets first, then submits N users in parallel."""
import argparse
import concurrent.futures
import collections
import statistics
import time
import requests

p = argparse.ArgumentParser()
p.add_argument('--base-url', default='http://127.0.0.1:8080')
p.add_argument('--users', type=int, default=20)
p.add_argument('--qty', type=int, default=1)
p.add_argument('--reset', action='store_true', default=True)
args = p.parse_args()
base = args.base_url.rstrip('/')
if args.reset:
    r = requests.post(base + '/admin/reset', timeout=20)
    r.raise_for_status()

def buy(i):
    start = time.perf_counter()
    try:
        r = requests.post(base + '/orders', json={'user': f'u{i}', 'product': 'p1', 'qty': args.qty}, timeout=180)
        return r.status_code, time.perf_counter() - start, r.text
    except Exception as exc:
        return 'ERR', time.perf_counter() - start, str(exc)

start = time.perf_counter()
with concurrent.futures.ThreadPoolExecutor(max_workers=args.users) as pool:
    results = list(pool.map(buy, range(1, args.users + 1)))
elapsed = time.perf_counter() - start
counts = collections.Counter(str(r[0]) for r in results)
latencies = [r[1] for r in results]
print('HTTP status counts:', dict(counts))
print(f'Total wall time: {elapsed:.3f}s')
print(f'Mean request latency: {statistics.mean(latencies):.3f}s')
print(f'Median request latency: {statistics.median(latencies):.3f}s')
print('GET /state:')
state = requests.get(base + '/state', timeout=20)
print(state.status_code, state.text)
print('Detailed failures:')
for status, latency, body in results:
    if status not in (201, 409, 402):
        print(status, f'{latency:.3f}s', body)
