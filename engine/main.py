import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config, db
from .checks import arp_check, icmp_check, tcp_check
from .processor import process_result

VERSION = "0.1.0"
TICK_SECONDS = 3
HEARTBEAT_SECONDS = 30
SETTINGS_REFRESH_SECONDS = 60

log = logging.getLogger("engine")
in_flight: set = set()
running: set = set()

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

async def check_one(dev, sem):
    failed = False
    try:
        async with sem:
            timeout = config.get_int("ping_timeout_ms")
            if dev["check_method"] == "tcp":
                res = await tcp_check(dev["ip_address"], dev["tcp_port"], timeout)
            elif dev["check_method"] == "arp":
                res = await arp_check(dev["ip_address"], config.get_int("ping_count"), timeout)
            else:
                res = await icmp_check(dev["ip_address"], config.get_int("ping_count"), timeout)
    except Exception:
        failed = True
        log.exception("Gagal memproses pemeriksaan %s", dev["ip_address"])
    if failed:
        await asyncio.sleep(10)  # cegah loop cepat jika database bermasalah
    in_flight.discard(dev["id"])

async def main():
    setup_logging()
    try:
        import ctypes
        if not ctypes.windll.shell32.IsUserAnAdmin():
            log.warning("Engine tidak berjalan sebagai Administrator: metode cek ARP bisa membaca "
                        "entri lama (cache) dan memberi hasil UP yang keliru.")
    except Exception:
        pass
    config.SETTINGS.update(await asyncio.to_thread(db.load_settings))
    await asyncio.to_thread(db.spread_overdue)
    sem = asyncio.Semaphore(config.get_int("max_concurrency"))

    for coro in (heartbeat_loop(), settings_loop()):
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
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Engine dihentikan")