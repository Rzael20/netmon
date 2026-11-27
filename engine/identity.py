import logging
import os
import random
import re
import socket
import struct
import subprocess

log = logging.getLogger("engine.identity")

_MAC_RE = re.compile(r"\b([0-9a-f]{2}(?:[-:][0-9a-f]{2}){5})\b", re.IGNORECASE)

def _norm_mac(s):
    h = re.sub(r"[^0-9a-fA-F]", "", s or "")
    if len(h) != 12 or h in ("000000000000", "ffffffffffff", "FFFFFFFFFFFF"):
        return None
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)).upper()

# ---------------------------------------------------------------- MAC
def _mac_via_sendarp(ip):
    """ARP lewat API Windows (iphlpapi.SendARP). Tanpa Npcap; hanya untuk subnet yang sama."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        dest = struct.unpack("=L", socket.inet_aton(ip))[0]
        buf = ctypes.create_string_buffer(8)
        length = wintypes.ULONG(6)
        rc = ctypes.windll.iphlpapi.SendARP(dest, 0, buf, ctypes.byref(length))
    except Exception:
        return None
    if rc != 0 or length.value != 6:
        return None
    return _norm_mac(buf.raw[:6].hex())

def _mac_via_arp_cache(ip):
    try:
        out = subprocess.run(["arp", "-a", ip], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0] == ip:
            m = _MAC_RE.search(line)
            if m:
                return _norm_mac(m.group(1))
    return None

def find_mac(ip):
    mac = _mac_via_sendarp(ip)
    if mac:
        return mac
    return _mac_via_arp_cache(ip)

# ----------------------------------------------------------- hostname
def _hostname_dns(ip):
    try:
        name = socket.gethostbyaddr(ip)[0]
    except OSError:
        return None
    name = (name or "").strip().rstrip(".")
    if not name or name == ip or name.lower().endswith(".in-addr.arpa"):
        return None
    return name[:255]

def _hostname_netbios(ip, timeout=1.5):
    """Pertanyaan NBSTAT (UDP 137). Mengembalikan nama komputer atau None."""
    pkt = (struct.pack(">HHHHHH", random.randint(0, 0xFFFF), 0, 1, 0, 0, 0)
           + b"\x20" + b"CK" + b"AA" * 15 + b"\x00" + struct.pack(">HH", 0x0021, 0x0001))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(pkt, (ip, 137))
        data, _ = s.recvfrom(1024)
    except OSError:
        return None
    finally:
        s.close()
    # header 12 + nama 34 + tipe 2 + kelas 2 + ttl 4 + panjang 2 = 56; lalu jumlah nama
    if len(data) < 57:
        return None
    off = 57
    for _ in range(data[56]):
        if off + 18 > len(data):
            break
        name = data[off:off + 15].decode("ascii", "ignore").strip()
        suffix = data[off + 15]
        flags = struct.unpack(">H", data[off + 16:off + 18])[0]
        off += 18
        if suffix == 0x00 and not (flags & 0x8000) and name:   # nama komputer (unik)
            return name
    return None

# --- Nama komputer dari tantangan NTLM lewat SMB2 (port 445), tanpa login.
# Server Windows menyebut nama komputernya sendiri saat menjawab negosiasi NTLM.
def _der(tag, payload):
    n = len(payload)
    if n < 0x80:
        length = bytes([n])
    elif n < 0x100:
        length = b"\x81" + bytes([n])
    else:
        length = b"\x82" + struct.pack(">H", n)
    return bytes([tag]) + length + payload

_OID_SPNEGO = bytes.fromhex("2b0601050502")
_OID_NTLMSSP = bytes.fromhex("2b06010401823702020a")

def _ntlm_negotiate():
    return (b"NTLMSSP\x00" + struct.pack("<II", 1, 0xE2888297)
            + struct.pack("<HHI", 0, 0, 40) + struct.pack("<HHI", 0, 0, 40)
            + struct.pack("<BBH3xB", 10, 0, 0, 15))

def _spnego_init(token):
    mech_types = _der(0xA0, _der(0x30, _der(0x06, _OID_NTLMSSP)))
    mech_token = _der(0xA2, _der(0x04, token))
    return _der(0x60, _der(0x06, _OID_SPNEGO) + _der(0xA0, _der(0x30, mech_types + mech_token)))

def _smb2(command, message_id, body):
    header = (b"\xfeSMB" + struct.pack("<HHIHHIIQIIQ", 64, 0, 0, command, 1, 0, 0, message_id, 0, 0, 0)
              + b"\x00" * 16)
    pkt = header + body
    return b"\x00" + struct.pack(">I", len(pkt))[1:] + pkt

def _recv_smb(sock):
    head = b""
    while len(head) < 4:
        chunk = sock.recv(4 - len(head))
        if not chunk:
            raise OSError("koneksi ditutup")
        head += chunk
    length = struct.unpack(">I", b"\x00" + head[1:4])[0]
    if length > 65536:
        raise OSError("respons terlalu besar")
    data = b""
    while len(data) < length:
        chunk = sock.recv(length - len(data))
        if not chunk:
            raise OSError("koneksi terputus")
        data += chunk
    return data

def _hostname_smb(ip, timeout=3.0):
    try:
        sock = socket.create_connection((ip, 445), timeout=timeout)
    except OSError:
        return None
    try:
        sock.settimeout(timeout)
        dialects = [0x0202, 0x0210, 0x0300, 0x0302]
        neg = (struct.pack("<HHHHI", 36, len(dialects), 1, 0, 0) + os.urandom(16) + b"\x00" * 8
               + b"".join(struct.pack("<H", d) for d in dialects))
        sock.sendall(_smb2(0, 0, neg))
        resp = _recv_smb(sock)
        if resp[:4] != b"\xfeSMB" or struct.unpack_from("<I", resp, 8)[0] != 0:
            return None
        token = _spnego_init(_ntlm_negotiate())
        setup = struct.pack("<HBBIIHHQ", 25, 0, 1, 0, 0, 88, len(token), 0) + token
        sock.sendall(_smb2(1, 1, setup))
        resp = _recv_smb(sock)
    except (OSError, struct.error):
        return None
    finally:
        sock.close()
    i = resp.find(b"NTLMSSP\x00\x02\x00\x00\x00")
    if i < 0:
        return None
    try:
        msg = resp[i:]
        ti_len, _max, ti_off = struct.unpack_from("<HHI", msg, 40)
        info = msg[ti_off:ti_off + ti_len]
        pairs, p = {}, 0
        while p + 4 <= len(info):
            av_id, av_len = struct.unpack_from("<HH", info, p)
            p += 4
            if av_id == 0:
                break
            pairs[av_id] = info[p:p + av_len].decode("utf-16-le", "ignore")
            p += av_len
    except struct.error:
        return None
    name = (pairs.get(1) or pairs.get(3) or "").strip()   # nama NetBIOS, cadangan nama DNS
    return name[:255] or None

# --- SNMP v2c (UDP 161): membaca sysName (OID 1.3.6.1.2.1.1.5.0).
# Community dibaca dari .env (SNMP_COMMUNITY), boleh beberapa dipisah koma.
def _snmp_communities():
    raw = os.getenv("SNMP_COMMUNITY", "")
    return [c.strip() for c in raw.split(",") if c.strip()]

def _hostname_snmp(ip, timeout=1.5):
    communities = _snmp_communities()
    if not communities:
        return None
    try:
        from scapy.layers.snmp import SNMP, SNMPget, SNMPvarbind
        from scapy.asn1.asn1 import ASN1_OID
    except Exception:
        return None
    for community in communities:
        pkt = SNMP(community=community.encode(),
                   PDU=SNMPget(varbindlist=[SNMPvarbind(oid=ASN1_OID("1.3.6.1.2.1.1.5.0"))]))
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout)
        try:
            s.sendto(bytes(pkt), (ip, 161))
            data, _ = s.recvfrom(4096)
        except OSError:
            continue
        finally:
            s.close()
        try:
            for vb in SNMP(data).PDU.varbindlist:
                raw = getattr(vb.value, "val", None)
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", "ignore")
                if isinstance(raw, str) and raw.strip():
                    return raw.strip()[:255]
        except Exception:
            continue
    return None

def detect_identity_sync(ip):
    mac = find_mac(ip)
    for source, fn in (("snmp", _hostname_snmp), ("dns", _hostname_dns),
                       ("netbios", _hostname_netbios), ("smb", _hostname_smb)):
        host = fn(ip)
        if host:
            return {"mac": mac, "hostname": host, "source": source}
    return {"mac": mac, "hostname": None, "source": None}

if __name__ == "__main__":
    import sys
    print(detect_identity_sync(sys.argv[1]))