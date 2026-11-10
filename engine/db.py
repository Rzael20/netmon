import socket
from contextlib import contextmanager

import pymysql
from pymysql.cursors import DictCursor

from . import config

@contextmanager
def connection():
    conn = pymysql.connect(
        **config.DB,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=10,
        init_command="SET time_zone = '+00:00'",  # sesi selalu UTC
        read_timeout=30,
        write_timeout=30,
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def load_settings() -> dict:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT setting_key, setting_value FROM settings")
        return {r["setting_key"]: r["setting_value"] for r in cur.fetchall()}

def fetch_due_devices(limit: int = 200):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, name, ip_address, check_method, tcp_port,
                      (manual_requested_at IS NOT NULL) AS manual
               FROM devices
               WHERE is_active = 1
                 AND (next_check_at IS NULL OR next_check_at <= UTC_TIMESTAMP(3))
               ORDER BY manual DESC, next_check_at
               LIMIT %s""",
            (limit,),
        )
        return cur.fetchall()

def spread_overdue(window_seconds: int = 60):
    """Saat engine start: sebar jadwal perangkat yang sudah lewat agar tidak serentak."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE devices
               SET next_check_at = UTC_TIMESTAMP(3) + INTERVAL FLOOR(RAND() * %s) SECOND
               WHERE is_active = 1
                 AND (next_check_at IS NULL OR next_check_at < UTC_TIMESTAMP(3))""",
            (window_seconds,),
        )

def beat(version: str):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO engine_heartbeat (id, last_beat_at, hostname, version)
               VALUES (1, UTC_TIMESTAMP(3), %s, %s) AS new
               ON DUPLICATE KEY UPDATE last_beat_at = new.last_beat_at,
                                       hostname = new.hostname,
                                       version = new.version""",
            (socket.gethostname(), version),
        )