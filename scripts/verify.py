#!/usr/bin/env python3
"""Validate the lab's stock, balance, payment and unfinished-transaction invariants."""
import argparse
import requests

p = argparse.ArgumentParser()
p.add_argument('--base-url', default='http://127.0.0.1:8080')
a = p.parse_args()
base = a.base_url.rstrip('/')
r = requests.get(base + '/state', timeout=20)
r.raise_for_status()
state = r.json()
stock_total = sum(state['stock'].values())
confirmed = state['orders'].get('CONFIRMED', 0)
pending = state['orders'].get('PENDING', 0)
negative_stock = {k:v for k,v in state['stock'].items() if v < 0}
negative_balances = {k:v for k,v in state['balances'].items() if v < 0}
charged_total = sum(1500-v for v in state['balances'].values())
checks = {
    'stock_not_negative': not negative_stock,
    'stock_sold_plus_remaining_equals_10': stock_total + confirmed == 10,
    'balances_not_negative': not negative_balances,
    'charged_equals_confirmed_times_1000': charged_total == confirmed * 1000,
    'no_pending_orders': pending == 0,
}
checks['tx_log_reachable'] = False
checks['participants_reachable'] = False
checks['no_prepared_participant_transactions'] = False
print('State:', state)
for key, ok in checks.items():
    print(('PASS' if ok else 'FAIL'), key)
try:
    log = requests.get(base + '/admin/tx-log', timeout=10)
    if log.ok:
        checks['tx_log_reachable'] = True
        log_rows = log.json()
        undecided = [x for x in log_rows if x.get('decision') in (None, 'STARTED')]
        checks['no_undecided_tx_log_rows'] = len(undecided) == 0
        unacked = [x for x in log_rows if x.get('decision') in ('COMMIT', 'ABORT') and (not x.get('warehouse_acked') or not x.get('bank_acked'))]
        checks['all_decisions_acknowledged'] = len(unacked) == 0
        print(('PASS' if not undecided else 'FAIL'), 'no_undecided_tx_log_rows', len(undecided))
        print(('PASS' if not unacked else 'FAIL'), 'all_decisions_acknowledged', len(unacked))
    else:
        checks['tx_log_reachable'] = False
        print('FAIL tx_log_reachable', log.status_code)
    participants = requests.get(base + '/admin/participants', timeout=10)
    if participants.ok:
        pdata = participants.json()
        reachable = all(isinstance(v, list) for v in pdata.values()) and {'warehouse', 'bank'} <= set(pdata)
        prepared_count = sum(len(v) for v in pdata.values() if isinstance(v, list))
        checks['participants_reachable'] = reachable
        checks['no_prepared_participant_transactions'] = reachable and prepared_count == 0
        print(('PASS' if reachable else 'FAIL'), 'participants_reachable')
        print(('PASS' if reachable and prepared_count == 0 else 'FAIL'), 'no_prepared_participant_transactions', prepared_count)
    else:
        checks['participants_reachable'] = False
        checks['no_prepared_participant_transactions'] = False
        print('FAIL participants_reachable', participants.status_code)
except Exception as exc:
    print('Could not inspect transaction states:', exc)
raise SystemExit(0 if all(checks.values()) else 1)
