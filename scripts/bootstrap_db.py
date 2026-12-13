#!/usr/bin/env python3
"""Create isolated DBs and application users. Run once with the RDS admin account."""
import os
import time
import pymysql

host = os.environ["DB_HOST"]
port = int(os.getenv("DB_PORT", "3306"))
admin_user = os.environ["DB_MASTER_USER"]
admin_password = os.environ["DB_MASTER_PASSWORD"]
users = {
    "shop": ("shop_user", os.environ["SHOP_DB_PASSWORD"]),
    "warehouse": ("warehouse_user", os.environ["WAREHOUSE_DB_PASSWORD"]),
    "bank": ("bank_user", os.environ["BANK_DB_PASSWORD"]),
}

last_error = None
for attempt in range(60):
    try:
        conn = pymysql.connect(host=host, port=port, user=admin_user, password=admin_password,
                               connect_timeout=5, autocommit=True, charset="utf8mb4")
        break
    except Exception as exc:
        last_error = exc
        print(f"Waiting for RDS ({attempt + 1}/60): {exc}", flush=True)
        time.sleep(10)
else:
    raise RuntimeError(f"RDS did not become available: {last_error}")

try:
    with conn.cursor() as cur:
        for database, (username, password) in users.items():
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{database}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )

            cur.execute(
                f"CREATE USER IF NOT EXISTS '{username}'@'%%' IDENTIFIED BY %s",
                (password,)
            )

            cur.execute(
                f"ALTER USER '{username}'@'%%' IDENTIFIED BY %s",
                (password,)
            )

            cur.execute(
                f"GRANT ALL PRIVILEGES ON `{database}`.* TO '{username}'@'%'"
            )

    print("Created shop, warehouse and bank databases and scoped users.", flush=True)

finally:
    conn.close()
