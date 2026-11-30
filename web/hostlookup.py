"""Mencari hostname perangkat klien dari IP-nya, dengan cache.
Tiga metode dijalankan bersamaan: DNS balik, NetBIOS (kueri UDP 137 langsung), dan ping -a."""
import ipaddress
import os
import re
import socket
import struct
import subprocess
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from time import monotonic

TIMEOUT = 4.0       # detik, total menunggu satu pencarian
TTL_OK = 600        # hasil berhasil disimpan 10 menit
TTL_NONE = 60       # hasil gagal disimpan 1 menit
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="hostlookup")
_cache = {}
_lock = threading.Lock()
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

def clean(name):
    """Nama berasal dari jaringan (tidak tepercaya): hanya karakter aman, maksimal 64."""
    if not name:
        return None
    name = re.sub(r"[^A-Za-z0-9._ -]", "", str(name)).strip()[:64]
    return name or None

def _rdns(ip):
    try:
        name = socket.gethostbyaddr(ip)[0].rstrip(".")
    except (OSError, UnicodeError):
        return None
    if not name or name == ip:
        return None
    return clean(name)

def _nbstat(ip):
    """Kueri NetBIOS node status langsung ke UDP 137: satu paket, tidak lewat nbtstat yang lambat."""
    try:
        if ipaddress.ip_address(ip).version != 4:
            return None
    except ValueError:
        return None
    query = (struct.pack(">HHHHHH", 0x1234, 0, 1, 0, 0, 0)
             + b"\x20" + b"CK" + b"A" * 30 + b"\x00" + struct.pack(">HH", 0x0021, 0x0001))
    data = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(1.2)
        for _ in range(2):                    # UDP bisa hilang: coba dua kali
            try:
                s.sendto(query, (ip, 137))
                data, _addr = s.recvfrom(2048)
                break
            except OSError:
                continue
    if not data or len(data) < 57:
        return None
    try:
        pos = 12
        pos += 2 if data[pos] & 0xC0 == 0xC0 else 34
        pos += 10                             # tipe, kelas, ttl, panjang data
        count = data[pos]
        pos += 1
        for _ in range(count):
            name = data[pos:pos + 15].decode("ascii", "ignore").strip()
            suffix = data[pos + 15]
            flags = int.from_bytes(data[pos + 16:pos + 18], "big")
            pos += 18
            if suffix == 0x00 and not flags & 0x8000:     # <00> UNIQUE = nama komputer
                return clean(name)
    except IndexError:
        return None
    return None

def _ping_a(ip):
    """ping -a satu paket: Windows menerjemahkan IP ke nama, dibaca dari pola 'nama [IP]'."""
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(
            ["ping", "-a", "-n", "1", "-w", "1000", ip], capture_output=True, text=True,
            errors="ignore", timeout=5, creationflags=_NOWIN).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"(\S+)\s+\[" + re.escape(ip) + r"\]", out or "")
    return clean(m.group(1)) if m else None

def _detect(ip):
    futs = [_pool.submit(f, ip) for f in (_rdns, _nbstat, _ping_a)]   # prioritas: DNS, NetBIOS, ping -a
    pending, deadline = set(futs), monotonic() + TIMEOUT
    while pending:
        done, pending = wait(pending, timeout=max(deadline - monotonic(), 0), return_when=FIRST_COMPLETED)
        if not done:
            break
        for f in futs:
            if f in done:
                try:
                    name = f.result()
                except Exception:
                    name = None
                if name:
                    return name
    return None

def lookup(ip):
    try:
        addr = ipaddress.ip_address(ip)       # validasi: hanya alamat IP yang boleh masuk
    except ValueError:
        return None
    ip = str(addr)
    if addr.is_loopback:
        return clean(socket.gethostname())    # dibuka dari server sendiri
    with _lock:
        hit = _cache.get(ip)
        if hit and monotonic() - hit[0] < (TTL_OK if hit[1] else TTL_NONE):
            return hit[1]
    name = _detect(ip)
    with _lock:
        _cache[ip] = (monotonic(), name)
    return name