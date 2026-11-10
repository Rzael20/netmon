import asyncio
import logging
import socket
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime, timedelta, timezone
from . import retention
from . import config, db
from .checks import arp_check, auto_check, icmp_check, tcp_check
from .processor import process_result

VERSION = "0.1.0"
TICK_SECONDS = 3
HEARTBEAT_SECONDS = 30
SETTINGS_REFRESH_SECONDS = 60

log = logging.getLogger("engine")
in_flight: set = set()
running: set = set()
_lock = None

def ensure_single_instance(port: int = 49731):
    """Cegah dua engine berjalan bersamaan di komputer yang sama."""
    global _lock
    _lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _lock.bind(("127.0.0.1", port))
    except OSError:
        print("Engine sudah berjalan di komputer ini. Hentikan yang lama terlebih dahulu.")
        sys.exit(1)

def setup_logging():
    Path("logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        "logs/engine.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    console = logging.StreamHandler()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in (file_handler, console):
        h.setFormatter(fmt)
        root.addHandler(h)

async def heartbeat_loop():
    while True:
        try:
            await asyncio.to_thread(db.beat, VERSION)
        except Exception:
            log.exception("Gagal menulis heartbeat")
        await asyncio.sleep(HEARTBEAT_SECONDS)

async def settings_loop():
    while True:
        await asyncio.sleep(SETTINGS_REFRESH_SECONDS)
        try:
            config.SETTINGS.update(await asyncio.to_thread(db.load_settings))
        except Exception:
            log.exception("Gagal memuat settings")

   async def retention_loop():
       """Setiap hari pukul 19.00 UTC (02.00 WIB)."""
       while True:
           now = datetime.now(timezone.utc)
           nxt = now.replace(hour=19, minute=0, second=0, microsecond=0)
           if nxt <= now:
               nxt += timedelta(days=1)
           await asyncio.sleep((nxt - now).total_seconds())
           try:
               res = await asyncio.to_thread(retention.run_detail_retention)
               log.info("Retensi selesai: %s", res)
           except Exception:
               log.exception("Retensi gagal")

async def run_check(dev):
    """Menjalankan pemeriksaan sesuai metode perangkat. Mengembalikan (hasil, metode_penentu)."""
    timeout = config.get_int("ping_timeout_ms")
    count = config.get_int("ping_count")
    method = dev["check_method"]
    if method == "auto":
        return await auto_check(dev["ip_address"], dev["tcp_port"], count, timeout)
    if method == "tcp":
        return await tcp_check(dev["ip_address"], dev["tcp_port"], timeout), "tcp"
    if method == "arp":
        return await arp_check(dev["ip_address"], count, timeout), "arp"
    return await icmp_check(dev["ip_address"], count, timeout), "icmp"

async def check_one(dev, sem):
    try:
        async with sem:
            res, used = await run_check(dev)
            await asyncio.wait_for(
                asyncio.to_thread(process_result, dev["id"], res, used, bool(dev["manual"])),
                timeout=60,
            )
    except Exception:
        log.exception("Gagal memproses pemeriksaan %s", dev["ip_address"])
        await asyncio.sleep(10)  # cegah loop cepat jika database atau jaringan bermasalah
    finally:
        in_flight.discard(dev["id"])

async def main():
    setup_logging()
    config.SETTINGS.update(await asyncio.to_thread(db.load_settings))
    await asyncio.to_thread(db.spread_overdue)
    sem = asyncio.Semaphore(config.get_int("max_concurrency"))

    for coro in (heartbeat_loop(), settings_loop(), retention_loop()):
        t = asyncio.create_task(coro)
        running.add(t)
        t.add_done_callback(running.discard)

    log.info("Engine mulai (versi %s)", VERSION)
    while True:
        try:
            for dev in await asyncio.to_thread(db.fetch_due_devices):
                if dev["id"] in in_flight:
                    continue
                in_flight.add(dev["id"])
                t = asyncio.create_task(check_one(dev, sem))
                running.add(t)
                t.add_done_callback(running.discard)
        except Exception:
            log.exception("Gagal membaca daftar perangkat")
        await asyncio.sleep(TICK_SECONDS)

if __name__ == "__main__":
    ensure_single_instance()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Engine dihentikan")