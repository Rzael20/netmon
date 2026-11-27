import os
import asyncio
import ipaddress
import re
import time
from dataclasses import dataclass
from typing import Optional

@dataclass
class CheckResult:
    success: bool
    latency_avg_ms: Optional[float]
    latency_min_ms: Optional[float]
    latency_max_ms: Optional[float]
    packet_loss_pct: int

# Contoh baris balasan Windows: "time=2ms" atau "time<1ms"
_TIME_RE = re.compile(r"([=<])\s*(\d+)\s*ms", re.IGNORECASE)

async def icmp_check(ip: str, count: int = 4, timeout_ms: int = 2000) -> CheckResult:
    ipaddress.ip_address(ip)  # validasi: tolak input yang bukan alamat IP
    proc = await asyncio.create_subprocess_exec(
        "ping", "-n", str(count), "-w", str(timeout_ms), ip,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(
            proc.communicate(), timeout=count * (timeout_ms / 1000 + 1) + 5
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return CheckResult(False, None, None, None, 100)

    replies, times = 0, []
    for line in out.decode(errors="ignore").splitlines():
        # Balasan sungguhan memuat "TTL="; "Destination host unreachable" tidak
        if "TTL=" in line.upper():
            replies += 1
            m = _TIME_RE.search(line)
            if m:
                times.append(0.5 if m.group(1) == "<" else float(m.group(2)))
    replies = min(replies, count)
    loss = round((count - replies) * 100 / count)
    if replies == 0:
        return CheckResult(False, None, None, None, loss)
    if not times:
        return CheckResult(True, None, None, None, loss)
    return CheckResult(True, sum(times) / len(times), min(times), max(times), loss)

async def tcp_check(ip: str, port: int, timeout_ms: int = 2000) -> CheckResult:
    ipaddress.ip_address(ip)
    t0 = time.perf_counter()
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port), timeout=timeout_ms / 1000
        )
        ms = (time.perf_counter() - t0) * 1000
        writer.close()
        await writer.wait_closed()
        return CheckResult(True, ms, ms, ms, 0)
    except (OSError, asyncio.TimeoutError):
        return CheckResult(False, None, None, None, 100)

def _sendarp_once(ip: str):
    """Satu permintaan ARP lewat API Windows (iphlpapi.SendARP). Tanpa Npcap.
    Mengembalikan (berhasil, ms). Batas tunggu ditentukan Windows (sekitar 3 detik)."""
    import ctypes
    import socket
    import struct
    from ctypes import wintypes

    buf = ctypes.create_string_buffer(8)
    size = wintypes.ULONG(6)
    dest = struct.unpack("=L", socket.inet_aton(ip))[0]
    t0 = time.perf_counter()
    rc = ctypes.windll.iphlpapi.SendARP(dest, 0, buf, ctypes.byref(size))
    return rc == 0 and size.value == 6, (time.perf_counter() - t0) * 1000

def _arp_probe_sync(ip: str, count: int, timeout_ms: int) -> CheckResult:
    latencies = []
    if os.name == "nt":
        # timeout_ms tidak dipakai di Windows: SendARP punya batas tunggu sendiri
        for _ in range(count):
            ok, ms = _sendarp_once(ip)
            if ok:
                latencies.append(ms)
    else:
        from scapy.all import ARP, Ether, srp
        timeout = timeout_ms / 1000
        for _ in range(count):
            answered, _unanswered = srp(
                Ether(dst="ff:ff:ff:ff:ff:ff") / ARP(pdst=ip),
                timeout=timeout, verbose=False,
            )
            if answered:
                sent, received = answered[0]
                latencies.append(max((received.time - sent.sent_time) * 1000, 0.0))

    replies = len(latencies)
    loss = round((count - replies) * 100 / count)
    if replies == 0:
        return CheckResult(False, None, None, None, 100)
    return CheckResult(True, round(sum(latencies) / replies, 2),
                       round(min(latencies), 2), round(max(latencies), 2), loss)

async def arp_check(ip: str, count: int = 4, timeout_ms: int = 2000) -> CheckResult:
    address = ipaddress.ip_address(ip)
    if not isinstance(address, ipaddress.IPv4Address):
        raise ValueError("ARP hanya mendukung IPv4")
    if count < 1:
        raise ValueError("count harus minimal 1")
    return await asyncio.to_thread(_arp_probe_sync, str(address), count, timeout_ms)

# Urutan Auto; ubah di sini bila ingin ICMP lebih dulu, misalnya ("icmp", "tcp", "arp")
AUTO_ORDER = ("tcp", "icmp", "arp")

async def auto_check(ip: str, tcp_port, ping_count: int, timeout_ms: int):
    """Coba metode sesuai AUTO_ORDER, berhenti pada yang pertama berhasil.
    Mengembalikan (hasil, metode_penentu). Jika semuanya gagal: hasil tahap terakhir."""
    last = None
    for m in AUTO_ORDER:
        if m == "tcp":
            if not tcp_port:
                continue
            res = await tcp_check(ip, tcp_port, timeout_ms)
        elif m == "icmp":
            res = await icmp_check(ip, ping_count, timeout_ms)
        else:
            res = await arp_check(ip, 2, timeout_ms)
        last = (res, m)
        if res.success:
            return last
    return last

if __name__ == "__main__":
    import sys
    ip = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "icmp"
    if mode == "arp":
        print(asyncio.run(arp_check(ip)))
    elif mode == "auto":
        port = int(sys.argv[3]) if len(sys.argv) > 3 else None
        print(asyncio.run(auto_check(ip, port, 4, 2000)))
    else:
        print(asyncio.run(icmp_check(ip)))