import pymysql
from pymysql.cursors import DictCursor
from services.common.config import DB_CONFIG


def connect():
    cfg = dict(DB_CONFIG)
    cfg.pop("cursorclass", None)
    cfg["cursorclass"] = DictCursor
    return pymysql.connect(**cfg)


def initialize_schema(statements):
    conn = connect()
    try:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
