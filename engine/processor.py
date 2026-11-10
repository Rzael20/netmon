import logging
import random
from datetime import datetime, timedelta, timezone

from . import config
from .db import connection

log = logging.getLogger("engine.processor")

def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

def process_result(device_id: int, result, method: str, manual: bool = False):
    threshold = config.get_int("down_threshold")
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM devices WHERE id = %s FOR UPDATE", (device_id,))
        dev = cur.fetchone()
        if dev is None or not dev["is_active"]:
            return  # dihapus atau dinonaktifkan saat sedang diperiksa

        now = _utc_now()
        interval = dev["interval_seconds"] or config.get_int("default_interval_seconds")
        failures = dev["consecutive_failures"]
        old_status = dev["status"]
        kind = "manual" if manual else ("retry" if failures > 0 else "regular")
        last_connect = dev["last_connect_at"]

        if result.success:
            new_failures, new_status = 0, "up"
            last_connect = now
            delay = interval
        else:
            new_failures = min(failures + 1, 250)
            if new_failures >= threshold:
                new_status = "down"
                recheck = config.get_int("down_recheck_seconds")
                delay = recheck if recheck > 0 else interval
            else:
                new_status = old_status
                delay = config.get_int("retry_interval_seconds")

        if delay == interval:
            delay += random.uniform(-5, 5)  # jitter agar tidak serentak
        next_check = now + timedelta(seconds=delay)

        cur.execute(
            """INSERT INTO check_results
               (device_id, checked_at, check_kind, method, success, latency_avg_ms,
                latency_min_ms, latency_max_ms, packet_loss_pct, status_after)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (device_id, now, kind, method, int(result.success), result.latency_avg_ms,
             result.latency_min_ms, result.latency_max_ms, result.packet_loss_pct, new_status),
        )

        if result.success and old_status == "down":
            cur.execute(
                """UPDATE incidents
                   SET recovered_at = %s,
                       duration_seconds = TIMESTAMPDIFF(SECOND, first_failure_at, %s)
                   WHERE device_id = %s AND recovered_at IS NULL""",
                (now, now, device_id),
            )
        elif new_status == "down" and old_status != "down":
            cur.execute(
                "SELECT id FROM incidents WHERE device_id = %s AND recovered_at IS NULL LIMIT 1",
                (device_id,),
            )
            if cur.fetchone() is None:
                cur.execute(
                    """SELECT MIN(checked_at) AS t FROM check_results
                       WHERE device_id = %s AND success = 0
                         AND checked_at > COALESCE(%s, '1970-01-01')""",
                    (device_id, dev["last_connect_at"]),
                )
                first_failure = cur.fetchone()["t"] or now
                cur.execute(
                    """INSERT INTO incidents
                       (device_id, device_name, device_ip, first_failure_at, down_confirmed_at)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (device_id, dev["name"], dev["ip_address"], first_failure, now),
                )

        cur.execute(
            """UPDATE devices
               SET status = %s, consecutive_failures = %s, last_check_at = %s,
                   last_connect_at = %s, last_latency_ms = %s, last_packet_loss = %s,
                   next_check_at = %s, last_method = %s
               WHERE id = %s""",
            (new_status, new_failures, now, last_connect, result.latency_avg_ms,
             result.packet_loss_pct, next_check, method, device_id),
        )

        if manual:
            cur.execute("UPDATE devices SET manual_requested_at = NULL WHERE id = %s", (device_id,))

        if new_status != old_status:
            log.info("%s (%s): %s -> %s", dev["name"], dev["ip_address"], old_status, new_status)