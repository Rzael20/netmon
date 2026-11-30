"""Speedtest manual dari server ke perangkat: ping/jitter lewat ICMP, download/upload lewat iperf3.
Satu tes pada satu waktu (loop memproses antrean secara berurutan)."""
import asyncio
import ipaddress
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from . import config
from .checks import _TIME_RE
from .db import connection

log = logging.getLogger("engine.speedtest")

TICK_SECONDS = 2
PAUSE_BETWEEN_DIRECTIONS = 1.5   # beri waktu iperf3 server di perangkat siap menerima koneksi berikutnya
QUEUE_EXPIRE_MINUTES = 5

def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))

@dataclass
class PingStats:
    ok: bool
    avg_ms: Optional[float] = None
    min_ms: Optional[float] = None
    max_ms: Optional[float] = None
    jitter_ms: Optional[float] = None
    loss_pct: int = 100

async def measure_ping(ip: str, count: int, timeout_ms: int = 2000) -> PingStats:
    ipaddress.ip_address(ip)   # tolak input yang bukan alamat IP
    proc = await asyncio.create_subprocess_exec(
        "ping", "-n", str(count), "-w", str(timeout_ms), ip,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(
            proc.communicate(), timeout=count * (timeout_ms / 1000 + 1) + 5)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return PingStats(False)

    replies, times = 0, []
    for line in out.decode(errors="ignore").splitlines():
        if "TTL=" in line.upper():
            replies += 1
            m = _TIME_RE.search(line)
            if m:
                times.append(0.5 if m.group(1) == "<" else float(m.group(2)))
    replies = min(replies, count)
    loss = round((count - replies) * 100 / count)
    if replies == 0 or not times:
        return PingStats(replies > 0, loss_pct=loss)
    # Jitter = rata-rata selisih RTT antar paket berurutan
    diffs = [abs(b - a) for a, b in zip(times, times[1:])]
    jitter = sum(diffs) / len(diffs) if diffs else 0.0
    return PingStats(True, round(sum(times) / len(times), 2), min(times), max(times),
                     round(jitter, 2), loss)

async def run_iperf(ip: str, port: int, seconds: int, limit_mbps: int, reverse: bool) -> float:
    """Mengembalikan throughput dalam Mbps. reverse=False: server ke perangkat (download perangkat);
    reverse=True: perangkat ke server (upload perangkat)."""
    ipaddress.ip_address(ip)
    cmd = [config.IPERF3_PATH, "-c", ip, "-p", str(int(port)), "-t", str(seconds),
           "-O", "1", "-P", "1", "-J", "--connect-timeout", "5000"]
    if limit_mbps > 0:
        cmd += ["-b", f"{limit_mbps}M"]
    if reverse:
        cmd.append("-R")
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except FileNotFoundError:
        raise RuntimeError("iperf3.exe tidak ditemukan (periksa IPERF3_PATH di .env)")
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=seconds + 25)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError("iperf3 melewati batas waktu")

    try:
        data = json.loads(out.decode(errors="ignore") or "{}")
    except ValueError:
        raise RuntimeError("Keluaran iperf3 tidak dapat dibaca")
    if data.get("error"):
        raise RuntimeError(str(data["error"])[:150])
    end = data.get("end") or {}
    summary = end.get("sum_received") or end.get("sum_sent") or {}
    bps = summary.get("bits_per_second")
    if not bps:
        raise RuntimeError("iperf3 tidak mengembalikan hasil")
    return round(bps / 1_000_000, 2)

async def execute(dev) -> dict:
    ip = dev["ip_address"]
    seconds = _clamp(config.get_int("speedtest_duration_seconds"), 3, 15)
    limit = _clamp(config.get_int("speedtest_limit_mbps"), 0, 1000)   # 0 = tanpa batas
    count = _clamp(config.get_int("speedtest_ping_count"), 5, 30)
    mode = dev["speedtest_mode"]
    problems = []

    ping = await measure_ping(ip, count, config.get_int("ping_timeout_ms"))
    if not ping.ok:
        problems.append("Ping tidak dibalas (ICMP mungkin diblokir)")

    download = upload = None
    if mode == "iperf3":
        port = dev["speedtest_port"] or 5201
        try:
            download = await run_iperf(ip, port, seconds, limit, reverse=False)
        except Exception as e:
            problems.append(f"Download: {e}")
        await asyncio.sleep(PAUSE_BETWEEN_DIRECTIONS)
        try:
            upload = await run_iperf(ip, port, seconds, limit, reverse=True)
        except Exception as e:
            problems.append(f"Upload: {e}")

    measured = ping.ok or download is not None or upload is not None
    return {
        "status": "done" if measured else "failed",
        "mode": mode,
        "ping": ping, "download": download, "upload": upload,
        "duration": seconds if mode == "iperf3" else None,
        "limit": limit if mode == "iperf3" else None,
        "error": "; ".join(problems)[:255] or None,
    }

# ---------- akses database ----------
def _recover_running():
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE speedtest_results SET status='failed', finished_at=%s, "
            "error_message='Engine berhenti saat tes berjalan' WHERE status='running'",
            (_utc_now(),))

def _claim_next():
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE speedtest_results SET status='failed', finished_at=%s, "
            "error_message='Permintaan kedaluwarsa' "
            "WHERE status='queued' AND requested_at < %s",
            (_utc_now(), _utc_now() - __import__("datetime").timedelta(minutes=QUEUE_EXPIRE_MINUTES)))
        cur.execute("SELECT id, device_id FROM speedtest_results "
                    "WHERE status='queued' ORDER BY id LIMIT 1")
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute("UPDATE speedtest_results SET status='running', started_at=%s "
                    "WHERE id=%s AND status='queued'", (_utc_now(), row["id"]))
        if cur.rowcount != 1:
            return None
        cur.execute("SELECT * FROM devices WHERE id=%s", (row["device_id"],))
        return row["id"], cur.fetchone()

def _save(run_id: int, r: dict):
    p = r.get("ping")
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE speedtest_results
               SET status=%s, finished_at=%s, mode_used=%s,
                   ping_avg_ms=%s, ping_min_ms=%s, ping_max_ms=%s, jitter_ms=%s, packet_loss_pct=%s,
                   download_mbps=%s, upload_mbps=%s, duration_seconds=%s, limit_mbps=%s,
                   error_message=%s
               WHERE id=%s""",
            (r["status"], _utc_now(), r.get("mode"),
             p.avg_ms if p else None, p.min_ms if p else None, p.max_ms if p else None,
             p.jitter_ms if p else None, p.loss_pct if p else None,
             r.get("download"), r.get("upload"), r.get("duration"), r.get("limit"),
             r.get("error"), run_id))

async def _run_one(run_id: int, dev):
    try:
        if dev is None or not dev["is_active"]:
            result = {"status": "failed", "error": "Perangkat tidak ditemukan atau nonaktif"}
        else:
            result = await execute(dev)
            log.info("Speedtest %s (%s): %s", dev["name"], dev["ip_address"], result["status"])
    except Exception as e:
        log.exception("Speedtest gagal")
        result = {"status": "failed", "error": f"Kesalahan internal: {e}"[:255]}
    await asyncio.to_thread(_save, run_id, result)

async def speedtest_loop():
    try:
        await asyncio.to_thread(_recover_running)
    except Exception:
        log.exception("Gagal memulihkan speedtest yang menggantung")
    while True:
        try:
            claimed = await asyncio.to_thread(_claim_next)
            if claimed:
                await _run_one(*claimed)   # berurutan: satu tes pada satu waktu
                continue
        except Exception:
            log.exception("Loop speedtest gagal")
        await asyncio.sleep(TICK_SECONDS)

if __name__ == "__main__":
    # Uji mandiri tanpa database: python -m engine.speedtest 192.168.1.77 5201
    import sys

    async def _demo(ip, port):
        print(await measure_ping(ip, 10))
        print("download Mbps:", await run_iperf(ip, port, 5, 50, False))
        await asyncio.sleep(PAUSE_BETWEEN_DIRECTIONS)
        print("upload Mbps:", await run_iperf(ip, port, 5, 50, True))

    asyncio.run(_demo(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5201))