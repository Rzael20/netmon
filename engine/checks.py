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

if __name__ == "__main__":
    import sys
    print(asyncio.run(icmp_check(sys.argv[1])))