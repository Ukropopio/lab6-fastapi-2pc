#!/usr/bin/env python3
import os, time, pymysql
for attempt in range(90):
    try:
        conn = pymysql.connect(host=os.environ['DB_HOST'], port=int(os.getenv('DB_PORT','3306')),
            user=os.environ['DB_USER'], password=os.environ['DB_PASSWORD'], database=os.environ['DB_NAME'],
            connect_timeout=4)
        conn.close(); print('Database is ready.'); break
    except Exception as exc:
        print(f'Database not ready ({attempt+1}/90): {exc}', flush=True); time.sleep(5)
else:
    raise SystemExit('Database was not ready in time')
