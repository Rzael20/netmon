import os
from dotenv import load_dotenv

load_dotenv()

# Jalur iperf3.exe; diatur lewat .env (bukan tabel settings) agar tidak bisa diubah dari web
IPERF3_PATH = os.getenv("IPERF3_PATH", "iperf3")

DB = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "3306")),
    "user": os.environ["DB_USER"],
    "password": os.environ["DB_PASSWORD"],
    "database": os.getenv("DB_NAME", "netmon"),
}

# Nilai awal; ditimpa oleh isi tabel settings
SETTINGS = {
    "default_interval_seconds": "300",
    "retry_interval_seconds": "60",
    "down_threshold": "3",
    "down_recheck_seconds": "60",   # 0 = pakai interval normal saat DOWN
    "ping_count": "4",
    "ping_timeout_ms": "2000",
    "max_concurrency": "20",
    "identity_refresh_hours": "0",
    "speedtest_duration_seconds": "5",
    "speedtest_limit_mbps": "50",
    "speedtest_ping_count": "10",
}

def get_int(key: str) -> int:
    return int(SETTINGS[key])