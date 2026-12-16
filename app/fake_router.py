"""RouterOS API server palsu untuk pengujian lokal.

Meniru perilaku /login klasik (token challenge -> !done) dan menjawab
perintah print/add/set/remove/ping/export dari tabel data tiruan, sehingga
aplikasi web dapat diuji end-to-end tanpa perangkat MikroTik fisik.

Jalankan:  python fake_router.py [port]   (default 18728)
Lalu pada halaman koneksi aplikasi isi:
    Host: 127.0.0.1   Port: 18728   User: admin   Password: (kosong)
"""

import hashlib
import re
import socket
import struct
import sys
import threading

# ------------------------------------------------------------------ protocol


def encode_word(word: str) -> bytes:
    b = word.encode("utf-8")
    ln = len(b)
    if ln < 0x80:
        head = struct.pack("!B", ln)
    elif ln < 0x4000:
        head = struct.pack("!H", ln | 0x8000)
    elif ln < 0x200000:
        head = struct.pack("!I", ln | 0xC0000000)[1:]
    elif ln < 0x10000000:
        head = struct.pack("!I", ln | 0xE0000000)
    else:
        head = b"\xF0" + struct.pack("!Q", ln)[:5]
    return head + b


class Reader:
    """Pembaca stream yang aman terhadap potongan TCP."""

    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()

    def read_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(max(1, n - len(self.buf)))
            if not chunk:
                raise ConnectionError("peer closed")
            self.buf += chunk
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def read_word(self):
        b0 = self.read_exact(1)[0]
        if b0 & 0x80 == 0:
            ln = b0
            extra = 0
        elif b0 & 0xC0 == 0x80:
            rest = self.read_exact(1)
            ln = ((b0 & ~0xC0) << 8) | rest[0]
            extra = 0
        elif b0 & 0xE0 == 0xC0:
            rest = self.read_exact(2)
            ln = ((b0 & ~0xE0) << 16) | int.from_bytes(rest, "big")
            extra = 0
        elif b0 & 0xF0 == 0xE0:
            rest = self.read_exact(3)
            ln = ((b0 & ~0xF0) << 24) | int.from_bytes(rest, "big")
            extra = 0
        else:
            rest = self.read_exact(7)
            ln = int.from_bytes(rest, "big")
            extra = 0
        _ = extra
        if ln == 0:
            return ""
        return self.read_exact(ln).decode("utf-8", errors="replace")


def send_words(sock, words):
    payload = b"".join(encode_word(w) for w in words) + b"\x00"
    sock.sendall(payload)


# ------------------------------------------------------------------ data

FAKE_IDENTITY = "Router-UjiCoba"
FAKE_VERSION = "7.15.3"
FAKE_PASSWORD = ""  # password login yang diterima (kosong = apa pun diterima)

TABLES = {
    "/interface": [
        {"name": "ether1", "type": "ether", "disabled": "false", "running": "true",
         "mac-address": "CC:2D:E0:11:22:33", "mtu": "1500", "arp": "enabled",
         "last-link-down-time": ""},
        {"name": "ether2", "type": "ether", "disabled": "false", "running": "false",
         "mac-address": "CC:2D:E0:11:22:34", "mtu": "1500", "arp": "enabled",
         "last-link-down-time": "dec/16/2026 10:00:00"},
        {"name": "bridge-lan", "type": "bridge", "disabled": "false", "running": "true",
         "mac-address": "CC:2D:E0:11:22:35", "mtu": "1500", "arp": "enabled",
         "last-link-down-time": ""},
    ],
    "/ip/address": [
        {"address": "192.168.1.2/24", "interface": "ether1", "actual-interface": "ether1",
         "invalid": "false", "dynamic": "true", "comment": "WAN"},
        {"address": "192.168.10.1/24", "interface": "bridge-lan", "actual-interface": "bridge-lan",
         "invalid": "false", "dynamic": "false", "comment": "LAN"},
    ],
    "/ip/dhcp-client": [
        {"interface": "ether1", "status": "bound", "address": "192.168.1.2/24",
         "gateway": "192.168.1.1", "dns-server": "192.168.1.1", "disabled": "false"},
    ],
    "/ip/dhcp-server": [
        {"name": "dhcp1", "interface": "bridge-lan", "disabled": "false",
         "address-pool": "none", "lease-time": "00:10:00"},
    ],
    "/ip/dhcp-server/lease": [
        {"address": "192.168.10.50", "mac-address": "AA:BB:CC:DD:EE:01",
         "host-name": "laptop-andi", "status": "bound", "expires-after": "00:08:12"},
        {"address": "192.168.10.51", "mac-address": "AA:BB:CC:DD:EE:02",
         "host-name": "hp-rina", "status": "bound", "expires-after": "00:09:40"},
    ],
    "/ip/dns/servers": [
        {"addresses": "8.8.8.8", "name": "google", "disabled": "false"},
        {"addresses": "1.1.1.1", "name": "cloudflare", "disabled": "false"},
    ],
    "/ip/route": [
        {"dst-address": "0.0.0.0/0", "gateway": "192.168.1.1", "distance": "1",
         "active-gateway": "192.168.1.1", "disabled": "false"},
    ],
    "/ip/firewall/mangle": [
        {"chain": "prerouting", "action": "mark-connection", "comment": "contoh-lama",
         "disabled": "false"},
    ],
    "/ip/firewall/filter": [
        {"chain": "input", "action": "accept", "protocol": "tcp", "dst-port": "8291",
         "in-interface": "bridge-lan", "comment": "winbox-lan", "disabled": "false"},
    ],
    "/ip/firewall/nat": [
        {"chain": "srcnat", "action": "masquerade", "out-interface": "ether1",
         "comment": "internet-LAN", "disabled": "false"},
    ],
    "/queue/simple": [
        {"name": "q-laptop", "target": "192.168.10.50/32", "max-limit": "5M/2M",
         "disabled": "false", "comment": "Andi"},
    ],
    "/ip/hotspot/user": [
        {"name": "tamu", "password": "tamu123", "profile": "default",
         "limit-bytes-in": "0", "limit-bytes-out": "0", "disabled": "false"},
    ],
    "/ip/arp": [
        {"address": "192.168.10.50", "mac-address": "AA:BB:CC:DD:EE:01",
         "interface": "bridge-lan", "dynamic": "true"},
    ],
}

# salinan kerja agar add/remove/set terlihat berubah selama sesi berjalan
_state_lock = threading.Lock()


def fresh_tables():
    import copy

    return copy.deepcopy(TABLES)


def resource_row():
    total_mem = 134217728
    free_mem = 67108864
    return {
        "architecture-name": "mipsbe",
        "board-name": "hAP ac2",
        "cpu-load": "4",
        "version": FAKE_VERSION,
        "uptime": "3d4h12m8s",
        "total-memory": str(total_mem),
        "free-memory": str(free_mem),
        "total-hdd-storage": "0",
        "free-hdd-storage": "0",
    }


ID_COUNTER = [0]


def next_id():
    ID_COUNTER[0] += 1
    return "*F%d" % ID_COUNTER[0]


# ------------------------------------------------------------------ handler

QUERY_RE = re.compile(r"^\?(?:([a-zA-Z-]+)=([^?]*))?$")


GLOBAL_TABLES = fresh_tables()


def handle_client(conn, addr):
    reader = Reader(conn)
    # state disimpan global antar koneksi (aplikasi web membuka koneksi per request)
    tables = GLOBAL_TABLES
    logged_in = False
    pending_token_login = False
    try:
        while True:
            words = []
            while True:
                w = reader.read_word()
                if w == "":
                    break
                words.append(w)
            if not words:
                continue
            path_cmd = words[0]
            args = words[1:]
            slash = path_cmd.rfind("/")
            base, cmd = path_cmd[:slash], path_cmd[slash + 1:]

            if cmd == "login":
                # Dukung dua metode login librouteros:
                # - plain (>=6.43): /login =name=.. =password=.. -> !done
                # - token (<6.43) : /login tanpa arg -> !re =ret=<token>,
                #   lalu /login kedua =name=.. =response=.. -> !done
                has_creds = any(a.startswith("=name=") or a.startswith("=response=")
                                for a in args)
                if not has_creds and not logged_in:
                    token_hex = hashlib.sha1(str(addr).encode()).hexdigest()[:32]
                    send_words(conn, ["!re", "=ret=" + token_hex])
                    pending_token_login = True
                    continue
                send_words(conn, ["!done"])
                logged_in = True
                pending_token_login = False
                continue

            if cmd == "quit":
                send_words(conn, ["!done"])
                return

            rows = tables.get(base)
            replies = []

            # --- tangani query-filter "?key=value" dari .select() librouteros
            filtered = False
            wanted_keys = set()
            clean_args = []
            for a in args:
                if a.startswith("?"):
                    filtered = True
                    m = re.match(r"^\?([^=]+)=(.*)$", a)
                    if m:
                        wanted_keys.add(m.group(1))
                else:
                    clean_args.append(a)

            if cmd == "print":
                if base == "/system/resource":
                    replies.append(["!re"] + ["=%s=%s" % kv for kv in resource_row().items()])
                elif base == "/system/identity":
                    replies.append(["!re", "=name=" + FAKE_IDENTITY])
                elif base == "/ip/dns":
                    servers = ",".join(
                        r["addresses"] for r in tables.get("/ip/dns/servers", [])
                        if r.get("disabled") != "true"
                    )
                    replies.append(["!re",
                                    "=servers=" + (servers or ""),
                                    "=allow-remote-requests=true"])
                elif rows is not None:
                    for i, r in enumerate(rows):
                        w = ["!re", "=.id=.id%d" % i]
                        w += ["=%s=%s" % kv for kv in r.items()]
                        replies.append(w)
            elif filtered and rows is not None:
                # perintah select()/query pada list biasa: balas baris terpilih
                for i, r in enumerate(rows):
                    if all(str(r.get(k, "")) == v for k, v in
                           [(m.group(1), m.group(2)) for m in
                            (re.match(r"^\?([^=]+)=(.*)$", a) for a in args if a.startswith("?"))
                            if m]):
                        w = ["!re", "=.id=.id%d" % i]
                        w += ["=%s=%s" % kv for kv in r.items()]
                        replies.append(w)
            elif cmd == "add":
                new = {}
                for a in args:
                    m = re.match(r"^=([^=]+)=(.*)$", a)
                    if m and m.group(1) != ".id":
                        new[m.group(1)] = m.group(2)
                if rows is not None:
                    new.setdefault("disabled", "false")
                    rows.append(new)
            elif cmd == "set":
                target = None
                patch = {}
                for a in args:
                    m = re.match(r"^=([^=]+)=(.*)$", a)
                    if not m:
                        continue
                    k, v = m.group(1), m.group(2)
                    if k == ".id":
                        target = v
                    else:
                        patch[k] = v
                if rows is not None and target:
                    tnum = target.lstrip("*")
                    idx = int(tnum.replace(".id", "") or 0) if tnum.startswith(".id") else None
                    if idx is not None and 0 <= idx < len(rows):
                        rows[idx].update(patch)
            elif cmd == "remove":
                if rows is not None:
                    for a in args:
                        m = re.match(r"^=\.id=(\S+)$", a)
                        if m:
                            ids = m.group(1).split(",")
                            for sid in ids:
                                num = sid.lstrip("*")
                                if num.startswith(".id"):
                                    idx = int(num.replace(".id", "") or 0)
                                    if 0 <= idx < len(rows):
                                        rows[idx]["__removed__"] = True
                    tables[base] = [r for r in rows if not r.get("__removed__")]
            elif cmd == "ping":
                addr_ping = ""
                count = 4
                size = 56
                for a in args:
                    m = re.match(r"^=address=(\S+)$", a)
                    if m:
                        addr_ping = m.group(1)
                    m = re.match(r"^=count=(\d+)$", a)
                    if m:
                        count = int(m.group(1))
                    m = re.match(r"^=size=(\d+)$", a)
                    if m:
                        size = int(m.group(1))
                for seq in range(count):
                    replies.append([
                        "!re",
                        "=seq=%d" % seq,
                        "=ttl=118",
                        "=time=%dms" % (8 + seq * 2),
                        "=size=%d" % size,
                        "=address=%s" % addr_ping,
                        "=packet-loss=0",
                    ])
                replies.append([
                    "!re",
                    "=received=%d" % count,
                    "=loss=0",
                    "=min-avg-max=8ms/10ms/14ms",
                ])
            elif cmd in ("export", "print-verbose"):
                lines = ["# software id = FAKE-TEST", "# model = hAP ac2", ""]
                for name, trows in tables.items():
                    for r in trows:
                        parts = " ".join("%s=%s" % kv for kv in r.items())
                        lines.append("set %s %s" % (name, parts))
                # RouterOS mengirim tiap baris export sebagai kata "=ret=<baris>"
                replies.append(["!re"] + ["=ret=" + ln for ln in lines])
            else:
                # perintah lain dianggap berhasil diam-diam
                pass

            for rep in replies:
                send_words(conn, rep)
            send_words(conn, ["!done"])
    except ConnectionError:
        pass
    except Exception as exc:  # noqa: BLE001
        print("fake router error:", exc, file=sys.stderr)
    finally:
        try:
            conn.close()
        except OSError:
            pass


def serve(port=18728):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(8)
    print("Fake RouterOS API listening on 127.0.0.1:%d" % port, flush=True)
    while True:
        c, a = srv.accept()
        threading.Thread(target=handle_client, args=(c, a), daemon=True).start()


if __name__ == "__main__":
    p = int(sys.argv[1]) if len(sys.argv) > 1 else 18728
    serve(p)
