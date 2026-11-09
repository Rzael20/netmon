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

_MAC_RE = re.compile(r"\b([0-9a-f]{2}(?:-[0-9a-f]{2}){5})\b", re.IGNORECASE)

async def _run(*args, timeout):
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return ""
    return out.decode(errors="ignore")

def _arp_probe_sync(ip: str, count: int, timeout_ms: int) -> CheckResult:
    from scapy.all import ARP, Ether, srp

    timeout = timeout_ms / 1000
    latencies = []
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

async def arp_check(
    ip: str,
    count: int = 4,
    timeout_ms: int = 2000
) -> CheckResult:
    address = ipaddress.ip_address(ip)

    if not isinstance(address, ipaddress.IPv4Address):
        raise ValueError("ARP hanya mendukung IPv4")

    if count < 1:
        raise ValueError("count harus minimal 1")

    return await asyncio.to_thread(
        _arp_probe_sync,
        str(address),
        count,
        timeout_ms
    )


if __name__ == "__main__":
    import sys
    fn = arp_check if len(sys.argv) > 2 and sys.argv[2] == "arp" else icmp_check
    print(asyncio.run(fn(sys.argv[1])))