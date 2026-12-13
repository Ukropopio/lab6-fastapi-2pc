#!/usr/bin/env python3
"""Send two simultaneous purchases for the same user (lab scenario 1.3)."""
import argparse
import concurrent.futures
import time
import requests

parser = argparse.ArgumentParser()
parser.add_argument('--base-url', default='http://127.0.0.1:8080')
parser.add_argument('--user', default='u1')
parser.add_argument('--reset', action='store_true', help='Reset the whole system before testing')
args = parser.parse_args()
base = args.base_url.rstrip('/')

if args.reset:
    response = requests.post(f'{base}/admin/reset', timeout=30)
    response.raise_for_status()


def buy(number: int):
    started = time.perf_counter()
    try:
        response = requests.post(
            f'{base}/orders',
            json={'user': args.user, 'product': 'p1', 'qty': 1},
            timeout=180,
        )
        return number, response.status_code, time.perf_counter() - started, response.text
    except requests.RequestException as exc:
        return number, 'ERR', time.perf_counter() - started, str(exc)


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(buy, (1, 2)))

for number, status, elapsed, body in results:
    print(f'Request {number}: HTTP {status}, {elapsed:.3f}s, {body}')

print('GET /state:')
state = requests.get(f'{base}/state', timeout=20)
print(state.status_code, state.text)

statuses = [result[1] for result in results]
if args.user == 'u1' and sorted(statuses) != [201, 402]:
    print('WARNING: expected exactly one 201 and one 402 for a fresh reset state.')
