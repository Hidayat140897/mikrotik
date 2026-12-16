"""Klien RouterOS (Mikrotik) via API RouterOS (port 8728).

Menggunakan library `librouteros`. Semua fungsi menerima parameter `conn`
berupa dict: {host, port, user, password} agar koneksi bersifat stateless
(dibuka-tutup per permintaan), cocok untuk aplikasi web.
"""

import ipaddress
from contextlib import contextmanager

from librouteros import connect
from librouteros.exceptions import LibRouterosError as RouterOsError


class MikrotikError(Exception):
    """Error umum koneksi/operasi Mikrotik dengan pesan yang ramah."""


@contextmanager
def mikrotik_session(conn: dict):
    """Membuka sesi API ke Mikrotik dan menutupnya otomatis."""
    host = (conn.get("host") or "").strip()
    port = int(conn.get("port") or 8728)
    user = conn.get("user") or "admin"
    password = conn.get("password") or ""

    if not host:
        raise MikrotikError("Host/IP Mikrotik belum diisi.")

    try:
        api = connect(username=user, password=password, host=host, port=port, timeout=10)
    except RouterOsError as exc:
        msg = str(exc).lower()
        if "no such command" in msg or "invalid" in msg or "denied" in msg or "failure" in msg:
            raise MikrotikError(f"Login ditolak router: periksa username/password. ({exc})")
        raise MikrotikError(f"Gagal login/berkomunikasi dengan router: {exc}")
    except OSError as exc:
        raise MikrotikError(
            f"Tidak dapat terhubung ke {host}:{port}. "
            "Pastikan Service API (8728) aktif di Winbox -> IP -> Services. "
            f"({exc.__class__.__name__}: {exc})"
        )
    except Exception as exc:  # noqa: BLE001
        raise MikrotikError(f"Gagal terhubung ke Mikrotik: {exc}")

    try:
        yield api
    except RouterOsError as exc:
        raise MikrotikError(f"Perintah ditolak RouterOS: {exc}")
    finally:
        try:
            api.close()
        except Exception:  # noqa: BLE001
            pass


def _rows(query) -> list[dict]:
    return [dict(row) for row in query]


def _normalize_keys(rows: list[dict]) -> list[dict]:
    """Kembalikan salinan dict dengan key yang mengandung '-' juga tersedia
    dalam bentuk '_' (mis. mac_address <-> mac-address) agar template fleksibel."""
    out = []
    for r in rows:
        nr = dict(r)
        for k, v in list(r.items()):
            if isinstance(k, str) and "-" in k:
                nr.setdefault(k.replace("-", "_"), v)
        out.append(nr)
    return out


# ---------------------------------------------------------------- Identitas

def get_identity(api) -> dict:
    """Ambil identitas & resource router dengan perintah print klasik.

    Kami sengaja TIDAK memakai .select() (query-filter "?key=value") karena
    beberapa build RouterOS menolak bentuk query tersebut. /system/resource/print
    dan /system/identity/print adalah perintah yang selalu tersedia.
    """
    info = {}
    try:
        for row in api("/system/resource/print"):
            d = _normalize_keys([dict(row)])[0]
            info.update(
                version=d.get("version"),
                board_name=d.get("board_name") or d.get("board-name"),
                cpu_load=d.get("cpu_load") or d.get("cpu-load"),
                uptime=d.get("uptime"),
                architecture=d.get("architecture") or d.get("architecture-name"),
                total_memory=d.get("total_memory") or d.get("total-memory"),
                free_memory=d.get("free_memory") or d.get("free-memory"),
            )
            break
    except RouterOsError:
        pass
    try:
        for row in api("/system/identity/print"):
            info["identity"] = dict(row).get("name")
            break
    except RouterOsError:
        pass
    return info


def test_connection(conn: dict) -> dict:
    with mikrotik_session(conn) as api:
        return get_identity(api)


# ---------------------------------------------------------------- Interface

def list_interfaces(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/interface").select(
                ".id", "name", "type", "disabled", "running",
                "mac_address", "arp", "mtu", "last_link_down_time",
            )
        ))


def set_interface_disabled(conn: dict, iface_id: str, disabled: bool) -> None:
    with mikrotik_session(conn) as api:
        api.path("/interface").update(**{".id": iface_id, "disabled": "yes" if disabled else "no"})


# ---------------------------------------------------------------- IP Address

def list_addresses(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/address").select(".id", "address", "interface", "disabled", "comment")
        ))


def add_address(conn: dict, address: str, interface: str, comment: str = "") -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/address").add(address=address, interface=interface, comment=comment)


def remove_address(conn: dict, addr_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/address").remove(addr_id)


# ---------------------------------------------------------------- DHCP Client (WAN)

def list_dhcp_clients(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/dhcp-client").select(
                ".id", "interface", "status", "address", "gateway",
                "dns_server", "disabled", "comment",
            )
        ))


def add_dhcp_client(conn: dict, interface: str, comment: str = "") -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/dhcp-client").add(interface=interface, comment=comment)


def remove_dhcp_client(conn: dict, dc_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/dhcp-client").remove(dc_id)


# ---------------------------------------------------------------- DHCP Server & Pool

def list_dhcp_servers(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/dhcp-server").select(
                ".id", "name", "interface", "address_pool", "lease_time", "disabled",
            )
        ))


def list_dhcp_leases(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/dhcp-server/lease").select(
                ".id", "address", "mac_address", "host_name", "status", "expires_after", "comment",
            )
        ))


def setup_dhcp_server(conn: dict, interface: str, network: str, gateway: str,
                      pool_start: str, pool_end: str, dns: str = "",
                      lease_time: str = "00:10:00") -> None:
    """Membuat address pool + dhcp-server (+ dhcp-network) dalam satu langkah."""
    with mikrotik_session(conn) as api:
        api.path("/ip/pool").add(name=f"pool-{interface}", ranges=f"{pool_start}-{pool_end}")
        api.path("/ip/dhcp-server").add(
            name=f"dhcp-{interface}",
            interface=interface,
            **{"address-pool": f"pool-{interface}", "lease-time": lease_time},
        )
        if dns:
            try:
                api.path("/ip/dhcp-network").add(address=network, gateway=gateway, dns=dns)
            except RouterOsError:
                pass


# ---------------------------------------------------------------- DNS

def get_dns(conn: dict) -> dict:
    with mikrotik_session(conn) as api:
        # gunakan print klasik; /ip/dns adalah config-listed, select() bisa
        # memicu "!bad command name" pada sebagian build RouterOS
        for row in api("/ip/dns/print"):
            d = _normalize_keys([dict(row)])[0]
            servers = (d.get("servers") or "").split(",")
            servers += [""] * (2 - len(servers))
            return {
                "primary": servers[0].strip(),
                "secondary": servers[1].strip(),
                "allow_remote_http": d.get("allow-remote-requests", "no"),
            }
    return {"primary": "", "secondary": "", "allow_remote_http": "no"}


def set_dns(conn: dict, primary: str, secondary: str = "", allow_remote: bool = False) -> None:
    with mikrotik_session(conn) as api:
        servers = ",".join([s.strip() for s in (primary, secondary) if s and s.strip()])
        kw = {"servers": servers}
        if allow_remote:
            kw["allow-remote-requests"] = "yes"
        api.path("/ip/dns").set(**kw)


# ---------------------------------------------------------------- Route

def list_routes(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/route").select(".id", "dst_address", "gateway", "distance", "disabled", "comment")
        ))


def add_route(conn: dict, dst: str, gateway: str, distance: int = 1, comment: str = "") -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/route").add(**{
            "dst-address": dst,
            "gateway": gateway,
            "distance": str(distance),
            "comment": comment,
        })


def remove_route(conn: dict, route_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/route").remove(route_id)


# ---------------------------------------------------------------- Firewall

def list_filter_rules(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/firewall/filter").select(
                ".id", "chain", "action", "src_address", "dst_address",
                "protocol", "dst_port", "connection_state", "disabled", "comment",
            )
        ))


def add_filter_rule(conn: dict, chain: str, action: str, src: str = "", dst: str = "",
                    protocol: str = "", dst_port: str = "", conn_state: str = "",
                    comment: str = "") -> None:
    with mikrotik_session(conn) as api:
        kw = {"chain": chain, "action": action, "comment": comment}
        if src:
            kw["src-address"] = src
        if dst:
            kw["dst-address"] = dst
        if protocol:
            kw["protocol"] = protocol
        if dst_port:
            kw["dst-port"] = dst_port
        if conn_state:
            kw["connection-state"] = conn_state
        api.path("/ip/firewall/filter").add(**kw)


def toggle_filter_rule(conn: dict, rule_id: str, disabled: bool) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/firewall/filter").update(
            **{".id": rule_id, "disabled": "yes" if disabled else "no"}
        )


def remove_filter_rule(conn: dict, rule_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/firewall/filter").remove(rule_id)


def apply_basic_firewall(conn: dict) -> list[str]:
    """Konfigurasi firewall dasar yang umum dipakai (aman untuk router RT/RW)."""
    cmds = []
    with mikrotik_session(conn) as api:
        rules = [
            dict(chain="input", action="accept", **{"connection-state": "established,related",
                 "comment": "Seting MikroTik App: izinkan koneksi lanjutan ke router"}),
            dict(chain="input", action="drop", **{"connection-state": "invalid",
                 "comment": "Seting MikroTik App: buang koneksi tidak valid ke router"}),
            dict(chain="forward", action="accept", **{"connection-state": "established,related",
                 "comment": "Seting MikroTik App: izinkan koneksi lanjutan"},),
            dict(chain="forward", action="drop", **{"connection-state": "invalid",
                 "comment": "Seting MikroTik App: buang koneksi tidak valid"}),
        ]
        for r in rules:
            api.path("/ip/firewall/filter").add(**r)
            cmds.append("/ip firewall filter add " + " ".join(f"{k}={v}" for k, v in r.items()))
    return cmds


# ---------------------------------------------------------------- NAT

def list_nat_rules(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/firewall/nat").select(
                ".id", "chain", "action", "src_address", "out_interface",
                "dst_address", "protocol", "dst_port", "to_addresses", "to_ports",
                "disabled", "comment",
            )
        ))


def add_masquerade(conn: dict, src: str, out_interface: str,
                   comment: str = "Internet sharing") -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/firewall/nat").add(**{
            "chain": "srcnat", "action": "masquerade",
            "src-address": src, "out-interface": out_interface, "comment": comment,
        })


def add_port_forward(conn: dict, proto: str, dst_port: str, to_addr: str,
                     to_port: str = "", in_interface: str = "", comment: str = "") -> None:
    with mikrotik_session(conn) as api:
        kw = {
            "chain": "dstnat", "action": "dst-nat",
            "protocol": proto, "dst-port": dst_port, "to-addresses": to_addr,
        }
        if to_port:
            kw["to-ports"] = to_port
        if in_interface:
            kw["in-interface"] = in_interface
        if comment:
            kw["comment"] = comment
        api.path("/ip/firewall/nat").add(**kw)


def remove_nat_rule(conn: dict, rule_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/firewall/nat").remove(rule_id)


# ---------------------------------------------------------------- Queue Simple

def list_simple_queues(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/queue/simple").select(
                ".id", "name", "target", "max_limit", "burst_limit", "disabled", "comment",
            )
        ))


def add_simple_queue(conn: dict, name: str, target: str, max_limit: str,
                     burst: str = "", comment: str = "") -> None:
    with mikrotik_session(conn) as api:
        kw = {"name": name, "target": target, "max-limit": max_limit}
        if burst:
            kw["burst-limit"] = burst
        if comment:
            kw["comment"] = comment
        api.path("/queue/simple").add(**kw)


def remove_simple_queue(conn: dict, q_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/queue/simple").remove(q_id)


# ---------------------------------------------------------------- Hotspot

def list_hotspot_users(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/hotspot/user").select(
                ".id", "name", "profile", "limit_uptime", "comment",
            )
        ))


def add_hotspot_user(conn: dict, name: str, password: str, profile: str = "default",
                     limit_uptime: str = "", comment: str = "") -> None:
    with mikrotik_session(conn) as api:
        kw = {"name": name, "password": password, "profile": profile}
        if limit_uptime:
            kw["limit-uptime"] = limit_uptime
        if comment:
            kw["comment"] = comment
        api.path("/ip/hotspot/user").add(**kw)


def remove_hotspot_user(conn: dict, user_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/hotspot/user").remove(user_id)


# ---------------------------------------------------------------- ARP / Tools

def list_arp(conn: dict) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api.path("/ip/arp").select(".id", "address", "mac_address", "interface", "dynamic", "comment")
        ))


def ping_test(conn: dict, address: str, count: int = 4) -> list[dict]:
    with mikrotik_session(conn) as api:
        return _normalize_keys(_rows(
            api("/ping", **{"address": address, "count": str(count)})
        ))


# ---------------------------------------------------------------- Export

def export_config(conn: dict) -> str:
    with mikrotik_session(conn) as api:
        lines = []
        # gunakan rawCmd agar kata "!data" tidak dibuang parser key=value
        for reply_word, words in _raw_sentences(api, "/export"):
            if reply_word == "!re":
                for w in words:
                    if w.startswith("=ret="):
                        lines.append(w[5:])
                    else:
                        lines.append(w)
        text = "\n".join(lines)
        return text if text.strip() else "# Hasil export kosong."


def _raw_sentences(api, cmd: str, *words: str):
    """Yield (reply_word, tuple_words) mentah dari satu respons API."""
    proto = api.protocol
    proto.writeSentence(cmd, *words)
    while True:
        reply_word, ws = proto.readSentence()
        yield reply_word, ws
        if reply_word == "!done":
            return



# ---------------------------------------------------------------- Quick Setup

def quick_lan_setup(conn: dict, interface: str, cidr: str, start: str, end: str,
                    dns_primary: str = "8.8.8.8", dns_secondary: str = "1.1.1.1") -> list[str]:
    """Setup LAN lengkap: IP router, DHCP server+pool, DNS. Mengembalikan daftar langkah."""
    ip, prefix = cidr.split("/")
    network = str(ipaddress.ip_network(f"{ip}/{int(prefix)}", strict=False))
    steps = []

    add_address(conn, f"{ip}/{prefix}", interface, comment="LAN - Seting MikroTik App")
    steps.append(f"IP Address {ip}/{prefix} pada interface {interface}")

    setup_dhcp_server(conn, interface, network, ip, start, end,
                      dns=f"{dns_primary},{dns_secondary}")
    steps.append(f"DHCP Server '{interface}' dibuat (pool {start} - {end})")

    set_dns(conn, dns_primary, dns_secondary, allow_remote=True)
    steps.append(f"DNS router diset ke {dns_primary}, {dns_secondary}")

    return steps


# ---------------------------------------------------------------- Load Balance

LB_TAG = "lb-app"


def list_mangle_rules(conn: dict) -> list[dict]:
    """Daftar rule mangle (chain prerouting/forward)."""
    with mikrotik_session(conn) as api:
        rows = _rows(api.path("/ip/firewall/mangle").select())
        return _normalize_keys(rows)


def remove_mangle_rule(conn: dict, rule_id: str) -> None:
    with mikrotik_session(conn) as api:
        api.path("/ip/firewall/mangle").remove(*(".id", rule_id))


def setup_per_connection_lb(conn: dict, wan_ifaces: list[str],
                            gateway1: str, gateway2: str = "",
                            dst_address: str = "0.0.0.0/0") -> list[str]:
    """Load balance metode Per Connection Classifier (PCC).

    Membuat: 2 mangle prerouting (connection-mark bolak-balik),
    2 route-mark mengikuti connection-mark, dan 2 default route ECMP.
    """
    if len(wan_ifaces) < 2:
        raise MikrotikError("Load balance PCC membutuhkan minimal 2 interface WAN.")
    w1, w2 = wan_ifaces[0], wan_ifaces[1]
    steps = []

    with mikrotik_session(conn) as api:
        mangle = api.path("/ip/firewall/mangle")

        # 1. Connection marks (bisa dihapus & dibuat ulang, idempotent)
        mangle.add(**{
            "chain": "prerouting", "dst-address": dst_address,
            "per-connection-classifier": f"both-addresses-and-ports:2/0",
            "action": "mark-connection", "new-connection-mark": "WAN_1",
            "comment": f"PCC LB {LB_TAG}", "disabled": "no"})
        mangle.add(**{
            "chain": "prerouting", "dst-address": dst_address,
            "per-connection-classifier": f"both-addresses-and-ports:2/1",
            "action": "mark-connection", "new-connection-mark": "WAN_2",
            "comment": f"PCC LB {LB_TAG}", "disabled": "no"})
        steps.append(f"Mangle connection-mark WAN_1 / WAN_2 (PCC 2/0 & 2/1) dibuat")

        # 2. Route marks
        mangle.add(**{
            "chain": "prerouting", "connection-mark": "WAN_1",
            "action": "mark-routing", "new-routing-mark": "WAN_1",
            "comment": f"PCC LB {LB_TAG}", "disabled": "no"})
        mangle.add(**{
            "chain": "prerouting", "connection-mark": "WAN_2",
            "action": "mark-routing", "new-routing-mark": "WAN_2",
            "comment": f"PCC LB {LB_TAG}", "disabled": "no"})
        steps.append("Mangle routing-mark WAN_1 / WAN_2 dibuat")

        # 3. Default route ECMP (satu baris, dua gateway) + per-mark
        routes = api.path("/ip/route")
        try:
            routes.add(**{"dst-address": "0.0.0.0/0", "gateway": f"{gateway1},{gateway2}",
                          "comment": f"ECMP LB {LB_TAG}", "disabled": "no"})
            steps.append(f"Default route ECMP via {gateway1} & {gateway2} dibuat")
        except RouterOsError:
            # Beberapa versi menolak multi-gateway tanpa sc-gateway; fallback distance
            routes.add(**{"dst-address": "0.0.0.0/0", "gateway": gateway1,
                          "comment": f"LB GW1 {LB_TAG}", "disabled": "no"})
            routes.add(**{"dst-address": "0.0.0.0/0", "gateway": gateway2,
                          "comment": f"LB GW2 {LB_TAG}", "disabled": "no"})
            steps.append(f"2 default route (distance sama) via {gateway1} & {gateway2}")

        for mark, gw in (("WAN_1", gateway1), ("WAN_2", gateway2)):
            try:
                routes.add(**{"dst-address": "0.0.0.0/0", "gateway": gw,
                              "routing-mark": mark,
                              "comment": f"LB {mark} {LB_TAG}", "disabled": "no"})
            except RouterOsError as exc:
                raise MikrotikError(
                    f"Gagal menambah route untuk routing-mark {mark}: {exc}. "
                    "Pastikan 'use-route-tagging' / versi RouterOS mendukung routing-mark.")
        steps.append("Default route per routing-mark (WAN_1, WAN_2) dibuat")

    return steps


def setup_simple_lb(conn: dict, wan_ifaces: list[str],
                    gateway1: str, gateway2: str) -> list[str]:
    """Load balance sederhana: ECMP (equal-cost multipath) saja, tanpa mangle."""
    if len(wan_ifaces) < 2:
        raise MikrotikError("Load balance ECMP membutuhkan minimal 2 interface WAN.")
    steps = []
    with mikrotik_session(conn) as api:
        routes = api.path("/ip/route")
        try:
            routes.add(**{"dst-address": "0.0.0.0/0",
                          "gateway": f"{gateway1},{gateway2}",
                          "comment": f"ECMP {LB_TAG}", "disabled": "no"})
            steps.append(f"Route ECMP 0.0.0.0/0 via {gateway1},{gateway2} dibuat")
        except RouterOsError:
            routes.add(**{"dst-address": "0.0.0.0/0", "gateway": gateway1,
                          "comment": f"ECMP GW1 {LB_TAG}", "disabled": "no"})
            routes.add(**{"dst-address": "0.0.0.0/0", "gateway": gateway2,
                          "comment": f"ECMP GW2 {LB_TAG}", "disabled": "no"})
            steps.append(f"2 default route (distance 1) via {gateway1} & {gateway2}")
    return steps


def remove_lb_config(conn: dict) -> list[str]:
    """Hapus semua rule mangle & route yang dibuat aplikasi (deteksi dari comment)."""
    steps = []
    with mikrotik_session(conn) as api:
        for row in list_mangle_rules(conn):
            if LB_TAG in str(row.get("comment", "")):
                rid = row.get(".id") or row.get("id")
                try:
                    api.path("/ip/firewall/mangle").remove(*(".id", rid))
                    steps.append(f"Mangle {rid} dihapus")
                except RouterOsError:
                    pass
        for row in _rows(api.path("/ip/route").select()):
            row = _normalize_keys([row])[0]
            if LB_TAG in str(row.get("comment", "")):
                rid = row.get(".id") or row.get("id")
                try:
                    api.path("/ip/route").remove(*(".id", rid))
                    steps.append(f"Route {rid} dihapus")
                except RouterOsError:
                    pass
    if not steps:
        raise MikrotikError("Tidak ada konfigurasi load balance buatan aplikasi yang ditemukan.")
    return steps


def get_lb_status(conn: dict) -> dict:
    """Ringkasan status load balance: mangle PCC, route ECMP/mark, traffic rate WAN."""
    mangles = [r for r in list_mangle_rules(conn) if LB_TAG in str(r.get("comment", ""))]
    with mikrotik_session(conn) as api:
        routes = _normalize_keys(_rows(api.path("/ip/route").select()))
    lb_routes = [r for r in routes if LB_TAG in str(r.get("comment", ""))
                 or "," in str(r.get("gateway", ""))]
    pcc_active = any("per-connection-classifier" in str(r) for r in mangles)
    ecmp_active = any("," in str(r.get("gateway", "")) for r in routes)
    marked = any(r.get("routing-mark") for r in lb_routes)
    return {
        "mangle_count": len(mangles),
        "route_count": len(lb_routes),
        "pcc_active": pcc_active,
        "ecmp_active": ecmp_active,
        "route_marked": marked,
        "routes": lb_routes,
    }
