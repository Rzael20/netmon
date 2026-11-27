"""Pendengar pasif: mempelajari hostname perangkat dari siaran jaringan (DHCP, NetBIOS, mDNS).
Hanya membaca; tidak mengirim paket apa pun dan tidak menyimpan isi paket selain nama dan alamat."""
import logging
import os
import queue
import re
import threading
import time

from scapy.all import BOOTP, DHCP, DNS, IP, UDP, Ether
from scapy.layers.netbios import NBNSHeader

log = logging.getLogger("engine.listener")

FILTER = "udp and (port 67 or port 68 or port 137)"
WRITE_EVERY = 3600      # nama yang sama untuk perangkat yang sama dicatat ulang paling cepat tiap jam

def _s(v):
    if isinstance(v, bytes):
        v = v.decode("utf-8", "ignore")
    return str(v).strip("\x00 .\r\n")

def _dns_records(sect):
    """Daftar record DNS; kompatibel dengan scapy lama (rantai payload) dan baru (list)."""
    if sect is None:
        return []
    if isinstance(sect, list):
        return list(sect)
    out = []
    while sect is not None and getattr(sect, "rrname", None) is not None:
        out.append(sect)
        nxt = sect.payload
        sect = nxt if getattr(nxt, "rrname", None) is not None else None
    return out

def _parse(pkt):
    out = []
    if UDP not in pkt:
        return out
    ip = pkt[IP].src if IP in pkt else None

    # DHCP: klien menyebut namanya (opsi 12) saat tersambung atau memperbarui alamat
    if DHCP in pkt and BOOTP in pkt:
        opts = {o[0]: o[1] for o in pkt[DHCP].options if isinstance(o, tuple) and len(o) >= 2}
        host = _s(opts.get("hostname", ""))
        if host:
            cmac = ":".join(f"{b:02X}" for b in bytes(pkt[BOOTP].chaddr)[:6])
            cip = opts.get("requested_addr") or (pkt[BOOTP].ciaddr if pkt[BOOTP].ciaddr != "0.0.0.0" else None)
            out.append({"source": "dhcp", "ip": cip, "mac": cmac, "name": host})
        return out

    # NetBIOS: dikaitkan lewat IP pengirim, bukan MAC header Ethernet
    if NBNSHeader in pkt and 137 in (pkt[UDP].sport, pkt[UDP].dport):
        h = pkt[NBNSHeader]
        if h.OPCODE in (5, 8, 9) and not h.RESPONSE:
            layer = h.payload
            name = _s(getattr(layer, "QUESTION_NAME", ""))
            if name and getattr(layer, "SUFFIX", 0) in (0, 0x20):
                out.append({"source": "netbios", "ip": ip, "mac": None, "name": name})
    return out

def parse_packet(pkt):
    """Satu paket rusak atau tidak biasa tidak boleh menghentikan pendengar."""
    try:
        return _parse(pkt)
    except Exception:
        return []

def _worker(q, stop, apply_fn):
    last = {}
    while not stop.is_set():
        try:
            f = q.get(timeout=1)
        except queue.Empty:
            continue
        key = (f["mac"] or f["ip"], f["name"].upper())
        now = time.time()
        if now - last.get(key, 0) < WRITE_EVERY:
            continue
        last[key] = now
        try:
            if apply_fn(f["mac"], f["ip"], f["name"], f["source"]):
                log.info("Hostname dari siaran %s: %s (%s) = %s", f["source"], f["ip"] or "-", f["mac"] or "-", f["name"])
        except Exception:
            log.exception("Gagal menyimpan nama hasil siaran")

def run(stop, apply_fn, iface=None):
    """Dijalankan di thread tersendiri. Menyala kembali sendiri jika pendengaran terputus."""
    try:
        from scapy.all import AsyncSniffer
    except Exception:
        log.warning("scapy tidak tersedia; pendengar hostname tidak dijalankan")
        return
    q = queue.Queue(maxsize=2000)
    threading.Thread(target=_worker, args=(q, stop, apply_fn), name="listener-writer", daemon=True).start()

    def on_packet(pkt):
        for f in parse_packet(pkt):
            if f["name"] and (f["mac"] or f["ip"]):
                try:
                    q.put_nowait(f)
                except queue.Full:
                    pass

    while not stop.is_set():
        sniffer = None
        try:
            sniffer = AsyncSniffer(filter=FILTER, store=False, iface=iface or None, prn=on_packet)
            sniffer.start()
            log.info("Pendengar hostname aktif (interface=%s)", iface or "bawaan")
            time.sleep(3)
            while not stop.is_set() and getattr(sniffer, "running", False):
                time.sleep(2)
        except Exception:
            log.exception("Pendengar hostname gagal dijalankan")
        finally:
            try:
                if sniffer is not None and getattr(sniffer, "running", False):
                    sniffer.stop()
            except Exception:
                pass
        if not stop.is_set():
            log.warning("Pendengar hostname berhenti; mencoba lagi 15 detik lagi")
            stop.wait(15)