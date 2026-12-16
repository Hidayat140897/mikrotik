"""Uji fungsionalitas dengan router Mikrotik palsu berbasis socket (protocol RouterOS API)."""

import hashlib
import re
import socket
import struct
import threading
import time


def encode_word(word: str) -> bytes:
    b = word.encode("utf-8")
    ln = len(b)
    if ln < 0x80:
        head = struct.pack("!B", ln)
    elif ln < 0x4000:
        head = struct.pack("!H", ln | 0x8000)
    elif ln < 0x200000:
        v = ln | 0xC0000000
        head = struct.pack("!I", v)[1:]
    elif ln < 0x10000000:
        head = struct.pack("!I", ln | 0xE0000000)
    else:
        head = b"\xF0" + struct.pack("!Q", ln)[:5]
    return head + b


def recv_word(sock):
    def read_len():
        b0 = sock.recv(1)
        if not b0:
            return None
        n = b0[0]
        if n & 0x80 == 0:
            return n
        if n & 0xC0 == 0x80:
            b1 = sock.recv(1)
            return ((n & ~0xC0) << 8) | b1[0]
        if n & 0xE0 == 0xC0:
            rest = sock.recv(3)
            return ((n & ~0xE0) << 24) | int.from_bytes(rest, "big")
        if n & 0xF0 == 0xE0:
            rest = sock.recv(4)
            return ((n & ~0xF0) << 32) | int.from_bytes(rest, "big")
        rest = sock.recv(8)
        return int.from_bytes(rest, "big")

    ln = read_len()
    if ln is None:
        return None
    data = b""
    while len(data) < ln:
        chunk = sock.recv(ln - len(data))
        if not chunk:
            return None
        data += chunk
    return data.decode("utf-8")


def send_sentence(sock, words):
    for w in words:
        sock.sendall(encode_word(w))
    sock.sendall(encode_word(""))


FAKE_TABLES = {
    "/interface": [
        {"!re": "", ".id": "*1", "name": "ether1", "type": "ether", "disabled": "false",
         "running": "true", "mac-address": "CC:2D:E0:11:22:33", "mtu": "1500", "arp": "enabled"},
        {"!re": "", ".id": "*2", "name": "bridge-lan", "type": "bridge", "disabled": "false",
         "running": "true", "mac-address": "CC:2D:E0:11:22:34", "mtu": "1500", "arp": "enabled"},
    ],
    "/ip/address": [
        {"!re": "", ".id": "*A", "address": "192.168.1.2/24", "interface": "ether1", "comment": "WAN"},
        {"!re": "", ".id": "*B", "address": "192.168.10.1/24", "interface": "bridge-lan", "comment": "LAN"},
    ],
    "/system/resource": [
        {"!re": "", "version": "7.15.3", "board-name": "hAP ac2", "cpu-load": "3",
         "uptime": "1w2h3m", "architecture-name": "mipsbe",
         "total-memory": "134217728", "free-memory": "67108864"},
    ],
    "/system/identity": [{"!re": "", "name": "Router-Rumah"}],
    "/ip/dhcp-client": [],
    "/ip/dhcp-server": [],
    "/ip/dhcp-server/lease": [],
    "/ip/route": [
        {"!re": "", ".id": "*R1", "dst-address": "0.0.0.0/0", "gateway": "192.168.1.1", "distance": "1"},
    ],
    "/ip/firewall/filter": [],
    "/ip/firewall/nat": [],
    "/queue/simple": [],
    "/ip/hotspot/user": [],
    "/ip/arp": [],
}


def handle_client(conn, addr):
    try:
        while True:
            words = []
            while True:
                w = recv_word(conn)
                if w is None:
                    return
                if w == "":
                    break
                words.append(w)
            path = words[0] if words else ""
            # command biasanya "<path>/<cmd>" mis. "/ip/address/print"
            cmd = path.rsplit("/", 1)[-1]
            base = path[: len(path) - len(cmd) - 1] if cmd != path else path
            if cmd == "login":
                send_sentence(conn, ["!done"])
                continue
            table = FAKE_TABLES.get(base)
            if cmd == "print" or (cmd.startswith("read") and table is not None):
                if table is not None:
                    for row in table:
                        send_sentence(conn, list(row.items()))
                send_sentence(conn, ["!done"])
            elif cmd == "ping":
                send_sentence(conn, ["seq=0", "ttl=118", "time=12ms"])
                send_sentence(conn, ["seq=1", "ttl=118", "time=10ms"])
                send_sentence(conn, ["!done"])
            elif cmd == "export":
                send_sentence(conn, ["# fake export\n/interface print"])
                send_sentence(conn, ["!done"])
            else:
                send_sentence(conn, ["!done"])
    except Exception as exc:  # noqa: BLE001
        print("fake server error:", exc)
    finally:
        conn.close()


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 18728))
    srv.listen(5)
    t = threading.Thread(target=lambda: accept_loop(srv), daemon=True)
    t.start()
    time.sleep(0.3)

    import mikrotik_client as mt

    conn = {"host": "127.0.0.1", "port": "18728", "user": "admin", "password": ""}
    info = mt.test_connection(conn)
    assert info["identity"] == "Router-Rumah", info
    assert info["version"] == "7.15.3", info
    print("test_connection OK:", info)

    ifaces = mt.list_interfaces(conn)
    assert ifaces[0]["name"] == "ether1" and ifaces[0].get("mac_address"), ifaces[0]
    print("list_interfaces OK:", [(i["name"], i.get("mac_address")) for i in ifaces])

    addrs = mt.list_addresses(conn)
    assert len(addrs) == 2
    print("list_addresses OK")

    routes = mt.list_routes(conn)
    assert routes[0].get("dst_address") == "0.0.0.0/0", routes
    print("list_routes OK")

    dns = mt.get_dns(conn)
    print("get_dns OK:", dns)

    steps = mt.quick_lan_setup(conn, "bridge-lan", "10.5.5.1/24", "10.5.5.10", "10.5.5.254")
    print("quick_lan_setup OK:", steps)

    cmds = mt.apply_basic_firewall(conn)
    assert len(cmds) == 4
    print("apply_basic_firewall OK")

    pings = mt.ping_test(conn, "8.8.8.8", 2)
    assert pings and pings[0].get("time"), pings
    print("ping_test OK:", pings)

    exp = mt.export_config(conn)
    assert "interface" in exp
    print("export_config OK")

    print("\nSEMUA UJI LOLOS ✅")


def accept_loop(srv):
    while True:
        c, a = srv.accept()
        threading.Thread(target=handle_client, args=(c, a), daemon=True).start()


if __name__ == "__main__":
    main()
