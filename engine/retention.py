import logging
import time

from . import config
from .db import connection, load_settings

log = logging.getLogger("engine.retention")
BATCH = 10000

def run_detail_retention():
    """Ringkas pemeriksaan lama ke daily_summaries (per hari UTC), lalu hapus detailnya."""
    days = config.get_int("detail_retention_days")
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT IGNORE INTO daily_summaries
                 (device_id, summary_date, latency_min_ms, latency_avg_ms, latency_max_ms,
                  avg_packet_loss, total_checks, failed_checks, uptime_pct)
               SELECT device_id, DATE(checked_at), MIN(latency_min_ms), AVG(latency_avg_ms),
                      MAX(latency_max_ms),
                      AVG(CASE WHEN relevant = 1 THEN packet_loss_pct END),
                      SUM(relevant = 1), SUM(relevant = 1 AND success = 0),
                      100 * SUM(relevant = 1 AND success = 1) / SUM(relevant = 1)
               FROM check_results
               WHERE checked_at < DATE(UTC_TIMESTAMP() - INTERVAL %s DAY)
               GROUP BY device_id, DATE(checked_at)
               HAVING SUM(relevant = 1) > 0""", (days,))
        summaries = cur.rowcount

    deleted = 0
    while True:
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM check_results WHERE checked_at < DATE(UTC_TIMESTAMP() - INTERVAL %s DAY) LIMIT %s",
                (days, BATCH))
            n = cur.rowcount
        deleted += n
        if n < BATCH:
            break
        time.sleep(0.2)
    return {"summaries_added": summaries, "rows_deleted": deleted}

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    config.SETTINGS.update(load_settings())
    print(run_detail_retention())