import logging
import random
from datetime import datetime, timedelta, timezone

from . import config
from .db import connection

log = logging.getLogger("engine.processor")

def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _aggregate(statuses):
    """Status perangkat dari status semua alamatnya: UP jika ada yang UP; DOWN jika ada yang DOWN
    dan tidak ada yang UP; selain itu UNKNOWN."""
    if "up" in statuses:
        return "up"
    if "down" in statuses:
        return "down"
    return "unknown"

def process_result(interface_id: int, result, method: str, manual: bool = False):
    threshold = config.get_int("down_threshold")
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT device_id FROM device_interfaces WHERE id = %s", (interface_id,))
        row = cur.fetchone()
        if row is None:
            return  # alamat dihapus saat sedang diperiksa
        device_id = row["device_id"]
        cur.execute("SELECT * FROM devices WHERE id = %s FOR UPDATE", (device_id,))
        dev = cur.fetchone()
        if dev is None or not dev["is_active"]:
            return  # dihapus atau dinonaktifkan saat sedang diperiksa
        cur.execute("SELECT * FROM device_interfaces WHERE device_id = %s ORDER BY id FOR UPDATE", (device_id,))
        ifaces = cur.fetchall()
        me = next((i for i in ifaces if i["id"] == interface_id), None)
        if me is None:
            return
        others = [i for i in ifaces if i["id"] != interface_id]

        now = _utc_now()
        interval = dev["interval_seconds"] or config.get_int("default_interval_seconds")
        old_dev_status = dev["status"]
        failures = me["consecutive_failures"]
        last_connect, fail_since = me["last_connect_at"], me["fail_since"]

        # --- status alamat ini ---
        if result.success:
            new_failures, new_if_status = 0, "up"
            last_connect, fail_since = now, None
        else:
            new_failures = min(failures + 1, 250)
            fail_since = fail_since or now
            if failures == 0:
                fail_since = now
            new_if_status = "down" if new_failures >= threshold else me["status"]

        # --- status perangkat (gabungan semua alamat) ---
        new_dev_status = _aggregate([new_if_status] + [o["status"] for o in others])

        # kegagalan alamat yang tidak dipakai (alamat lain sedang UP) bukan gangguan perangkat
        relevant = 1 if (result.success or not any(o["status"] == "up" for o in others)) else 0
        kind = "manual" if manual else ("retry" if failures > 0 else "regular")

        # --- jadwal pemeriksaan berikutnya untuk alamat ini ---
        if result.success:
            delay = interval
        elif me["status"] == "down":      # sudah terkonfirmasi gagal sebelumnya
            recheck = config.get_int("down_recheck_seconds")
            delay = (recheck if recheck > 0 else interval) if new_dev_status == "down" else interval
        else:
            delay = config.get_int("retry_interval_seconds")
        if delay == interval:
            delay += random.uniform(-5, 5)  # jitter agar tidak serentak
        next_check = now + timedelta(seconds=delay)

        cur.execute(
            """INSERT INTO check_results
               (device_id, interface_id, checked_at, check_kind, method, success, latency_avg_ms,
                latency_min_ms, latency_max_ms, packet_loss_pct, status_after, relevant)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (device_id, interface_id, now, kind, method, int(result.success), result.latency_avg_ms,
             result.latency_min_ms, result.latency_max_ms, result.packet_loss_pct, new_dev_status,
             relevant),
        )

        # --- gambaran terbaru seluruh alamat (untuk insiden dan kolom perangkat) ---
        view = []
        for i in ifaces:
            v = dict(i)
            if i["id"] == interface_id:
                v.update(status=new_if_status, consecutive_failures=new_failures, fail_since=fail_since,
                         last_check_at=now, last_connect_at=last_connect, last_method=method,
                         last_latency_ms=result.latency_avg_ms, last_packet_loss=result.packet_loss_pct,
                         next_check_at=next_check)
            view.append(v)

        # --- insiden: hanya saat perangkat secara keseluruhan DOWN ---
        if new_dev_status == "up" and old_dev_status == "down":
            cur.execute(
                """UPDATE incidents
                   SET recovered_at = %s,
                       duration_seconds = TIMESTAMPDIFF(SECOND, first_failure_at, %s)
                   WHERE device_id = %s AND recovered_at IS NULL""",
                (now, now, device_id),
            )
        elif new_dev_status == "down" and old_dev_status != "down":
            cur.execute(
                "SELECT id FROM incidents WHERE device_id = %s AND recovered_at IS NULL LIMIT 1",
                (device_id,),
            )
            if cur.fetchone() is None:
                # awal gangguan = kegagalan pertama alamat yang paling akhir masih terhubung
                connected = [v for v in view if v["last_connect_at"]]
                if connected:
                    first_failure = max(connected, key=lambda v: v["last_connect_at"])["fail_since"] or now
                else:
                    starts = [v["fail_since"] for v in view if v["fail_since"]]
                    first_failure = min(starts) if starts else now
                cur.execute(
                    """INSERT INTO incidents
                       (device_id, device_name, device_ip, first_failure_at, down_confirmed_at)
                       VALUES (%s,%s,%s,%s,%s)""",
                    (device_id, dev["name"], dev["ip_address"], first_failure, now),
                )

        # --- simpan status alamat ---
        cur.execute(
            """UPDATE device_interfaces
               SET status = %s, consecutive_failures = %s, fail_since = %s, last_check_at = %s,
                   last_connect_at = %s, last_method = %s, last_latency_ms = %s,
                   last_packet_loss = %s, next_check_at = %s
               WHERE id = %s""",
            (new_if_status, new_failures, fail_since, now, last_connect, method,
             result.latency_avg_ms, result.packet_loss_pct, next_check, interface_id),
        )

        # --- simpan status gabungan di perangkat ---
        # koneksi aktif = alamat UP yang paling baru terhubung; jika tidak ada, yang paling baru diperiksa
        ups = [v for v in view if v["status"] == "up" and v["last_connect_at"]]
        active = (max(ups, key=lambda v: v["last_connect_at"]) if ups
                  else max(view, key=lambda v: v["last_check_at"] or datetime.min))
        dev_last_connect = max([v["last_connect_at"] for v in view if v["last_connect_at"]] or [None])
        cur.execute(
            """UPDATE devices
               SET status = %s, consecutive_failures = %s, last_check_at = %s, last_connect_at = %s,
                   last_latency_ms = %s, last_packet_loss = %s, last_method = %s, next_check_at = %s
               WHERE id = %s""",
            (new_dev_status, min(v["consecutive_failures"] for v in view), now, dev_last_connect,
             active["last_latency_ms"], active["last_packet_loss"], active["last_method"],
             min(v["next_check_at"] for v in view if v["next_check_at"]), device_id),
        )

        # permintaan manual selesai bila semua alamat sudah diperiksa sejak permintaan itu
        if dev["manual_requested_at"] is not None:
            cur.execute(
                """UPDATE devices d SET d.manual_requested_at = NULL
                   WHERE d.id = %s AND NOT EXISTS (
                       SELECT 1 FROM device_interfaces i
                       WHERE i.device_id = d.id
                         AND (i.last_check_at IS NULL OR i.last_check_at < d.manual_requested_at))""",
                (device_id,),
            )

        if new_dev_status != old_dev_status:
            log.info("%s (%s): %s -> %s", dev["name"], me["ip_address"], old_dev_status, new_dev_status)