import asyncio
import logging
import os
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import config, db, identity, retention
from .checks import arp_check, auto_check, icmp_check, tcp_check
from .processor import process_result

VERSION = "0.5.0"
TICK_SECONDS = 2
HEARTBEAT_SECONDS = 30
SETTINGS_REFRESH_SECONDS = 60
IDENTITY_TICK_SECONDS = 5
THREAD_POOL_SIZE = 64     # pekerjaan yang memblokir (ARP scapy, DNS, database) tidak boleh saling menunggu

log = logging.getLogger("engine")
in_flight: set = set()
identity_in_flight: set = set()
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

async def identity_one(dev, sem):
    try:
        async with sem:
            found = await asyncio.wait_for(
                asyncio.to_thread(identity.detect_identity_sync, dev["ip_address"]), timeout=25)
        notes = await asyncio.to_thread(db.save_identity, dev["id"], found)
        log.info("Identitas %s (%s): mac=%s hostname=%s via %s", dev["name"], dev["ip_address"],
                 found["mac"], found["hostname"], found["source"])
        for n in notes or []:
            log.warning("%s (%s): %s", dev["name"], dev["ip_address"], n)
    except Exception:
        log.exception("Gagal mendeteksi identitas %s", dev["ip_address"])
        try:
            await asyncio.to_thread(db.mark_identity_checked, dev["id"])   # jangan diulang terus
        except Exception:
            pass
    finally:
        identity_in_flight.discard(dev["id"])

async def identity_loop():
    sem = asyncio.Semaphore(5)
    while True:
        try:
            refresh = config.get_int("identity_refresh_hours")
            for dev in await asyncio.to_thread(db.fetch_identity_candidates, refresh):
                if dev["id"] in identity_in_flight:
                    continue
                identity_in_flight.add(dev["id"])
                t = asyncio.create_task(identity_one(dev, sem))
                running.add(t)
                t.add_done_callback(running.discard)
        except Exception:
            log.exception("Gagal membaca daftar deteksi identitas")
        await asyncio.sleep(IDENTITY_TICK_SECONDS)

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

async def check_one(dev, sem, manual_sem):
    manual = bool(dev["manual"])
    queued = time.perf_counter()
    try:
        # Pemeriksaan manual punya antrean sendiri, jadi tidak menunggu pemeriksaan terjadwal
        async with (manual_sem if manual else sem):
            started = time.perf_counter()
            res, used = await run_check(dev)
            ran = time.perf_counter()
            await asyncio.wait_for(
                asyncio.to_thread(process_result, dev["interface_id"], res, used, manual), timeout=60)
        total = time.perf_counter() - queued
        if manual or total > 20:
            log.info("Pemeriksaan %s [%s] (%s)%s: antre %.1f d, periksa %.1f d, simpan %.1f d, "
                     "hasil=%s via %s", dev["name"], dev["label"] or "-", dev["ip_address"],
                     " [manual]" if manual else "", started - queued, ran - started,
                     time.perf_counter() - ran, "berhasil" if res.success else "gagal", used)
    except Exception:
        log.exception("Gagal memproses pemeriksaan %s", dev["ip_address"])
        try:   # jangan diulang tiap beberapa detik, dan jangan biarkan permintaan manual menggantung
            await asyncio.to_thread(db.defer_interface, dev["interface_id"], 60)
        except Exception:
            pass
    finally:
        in_flight.discard(dev["interface_id"])

async def main():
    setup_logging()
    asyncio.get_running_loop().set_default_executor(
        ThreadPoolExecutor(max_workers=THREAD_POOL_SIZE, thread_name_prefix="netmon"))
    config.SETTINGS.update(await asyncio.to_thread(db.load_settings))
    await asyncio.to_thread(db.spread_overdue)
    sem = asyncio.Semaphore(config.get_int("max_concurrency"))
    manual_sem = asyncio.Semaphore(config.get_int("max_concurrency"))

    for coro in (heartbeat_loop(), settings_loop(), retention_loop(), identity_loop()):
        t = asyncio.create_task(coro)
        running.add(t)
        t.add_done_callback(running.discard)

    if os.getenv("LISTENER_ENABLED", "1") == "1":
        try:
            from . import listener      # butuh scapy; tanpa scapy engine tetap berjalan
        except Exception:
            log.warning("scapy tidak tersedia; pendengar hostname tidak dijalankan")
        else:
            threading.Thread(target=listener.run, name="listener", daemon=True,
                             args=(threading.Event(), db.apply_observed_name,
                                   os.getenv("LISTENER_INTERFACE") or None)).start()
    
    log.info("Engine mulai (versi %s)", VERSION)
    while True:
        try:
            for dev in await asyncio.to_thread(db.fetch_due_interfaces):
                if dev["interface_id"] in in_flight:
                    continue
                in_flight.add(dev["interface_id"])
                t = asyncio.create_task(check_one(dev, sem, manual_sem))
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