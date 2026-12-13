import os


def env(name, default=None):
    value = os.getenv(name, default)
    return value.strip() if isinstance(value, str) else value


DB_CONFIG = {
    "host": env("DB_HOST", "127.0.0.1"),
    "port": int(env("DB_PORT", "3306")),
    "user": env("DB_USER", "root"),
    "password": env("DB_PASSWORD", ""),
    "database": env("DB_NAME", "shop"),
    "connect_timeout": int(env("DB_CONNECT_TIMEOUT", "5")),
    "read_timeout": int(env("DB_READ_TIMEOUT", "10")),
    "write_timeout": int(env("DB_WRITE_TIMEOUT", "10")),
    "charset": "utf8mb4",
    "cursorclass": None,
    "autocommit": False,
}

INTERNAL_API_TOKEN = env("INTERNAL_API_TOKEN", "")
WAREHOUSE_URL = env("WAREHOUSE_URL", "http://127.0.0.1:8081").rstrip("/")
BANK_URL = env("BANK_URL", "http://127.0.0.1:8082").rstrip("/")
SHOP_URL = env("SHOP_URL", "http://127.0.0.1:8080").rstrip("/")
S3_BUCKET = env("S3_BUCKET", "")
AWS_REGION = env("AWS_REGION", "us-east-1")
