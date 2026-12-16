"""Aplikasi Web Seting MikroTik (RouterOS API).

Jalankan:  python app.py  ->  buka http://localhost:5000
"""

from flask import Flask, flash, redirect, render_template, request, session, url_for

import mikrotik_client as mt

app = Flask(__name__)
app.secret_key = "ganti-dengan-secret-key-acak-yang-kuat"


# ---------------------------------------------------------------- util

def get_conn() -> dict:
    return {
        "host": session.get("mk_host", ""),
        "port": session.get("mk_port", "8728"),
        "user": session.get("mk_user", "admin"),
        "password": session.get("mk_pass", ""),
    }


def connected() -> bool:
    return bool(session.get("mk_connected"))


def guard():
    if not connected():
        flash("Silakan hubungkan ke MikroTik terlebih dahulu.", "warning")
        return redirect(url_for("index"))
    return None


@app.context_processor
def inject_globals():
    return {
        "connected": connected(),
        "mk_host": session.get("mk_host", ""),
        "mk_identity": session.get("mk_identity", {}),
    }


# ---------------------------------------------------------------- Koneksi

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/connect", methods=["POST"])
def connect_router():
    conn = {
        "host": request.form.get("host", "").strip(),
        "port": request.form.get("port", "8728").strip(),
        "user": request.form.get("user", "admin").strip(),
        "password": request.form.get("password", ""),
    }
    try:
        info = mt.test_connection(conn)
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("index"))

    session.update(
        mk_host=conn["host"], mk_port=conn["port"],
        mk_user=conn["user"], mk_pass=conn["password"],
        mk_connected=True, mk_identity=info,
    )
    flash(f"Berhasil terhubung ke {info.get('identity', conn['host'])} "
          f"({info.get('board_name', '')}) RouterOS {info.get('version', '')}", "success")
    return redirect(url_for("dashboard"))


@app.route("/disconnect")
def disconnect_router():
    for k in list(session.keys()):
        if k.startswith("mk_"):
            session.pop(k)
    flash("Koneksi ke MikroTik diputus.", "info")
    return redirect(url_for("index"))


# ---------------------------------------------------------------- Dashboard

@app.route("/dashboard")
def dashboard():
    r = guard()
    if r:
        return r
    conn = get_conn()
    errors = []
    ctx = {}
    try:
        ctx["identity"] = mt.test_connection(conn)
        session["mk_identity"] = ctx["identity"]
    except mt.MikrotikError as exc:
        errors.append(str(exc))
        ctx["identity"] = session.get("mk_identity", {})
    try:
        ctx["interfaces"] = mt.list_interfaces(conn)
    except mt.MikrotikError as exc:
        errors.append(str(exc))
        ctx["interfaces"] = []
    try:
        ctx["addresses"] = mt.list_addresses(conn)
    except mt.MikrotikError as exc:
        ctx["addresses"] = []
    ctx["errors"] = errors
    return render_template("dashboard.html", **ctx)


# ---------------------------------------------------------------- Interface

@app.route("/interface")
def interface_page():
    r = guard()
    if r:
        return r
    try:
        ifaces = mt.list_interfaces(get_conn())
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        ifaces = []
    return render_template("interface.html", interfaces=ifaces)


@app.route("/interface/toggle", methods=["POST"])
def interface_toggle():
    r = guard()
    if r:
        return r
    try:
        mt.set_interface_disabled(get_conn(), request.form["id"],
                                  request.form["disabled"] == "yes")
        flash("Status interface diperbarui.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("interface_page"))


# ---------------------------------------------------------------- IP Address

@app.route("/ip-address")
def ip_address_page():
    r = guard()
    if r:
        return r
    conn = get_conn()
    try:
        addrs = mt.list_addresses(conn)
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        addrs = []
    try:
        ifaces = mt.list_interfaces(conn)
    except mt.MikrotikError:
        ifaces = []
    return render_template("ip_address.html", addresses=addrs, interfaces=ifaces)


@app.route("/ip-address/add", methods=["POST"])
def ip_address_add():
    r = guard()
    if r:
        return r
    try:
        mt.add_address(get_conn(), request.form["address"].strip(),
                       request.form["interface"], request.form.get("comment", "").strip())
        flash("IP Address berhasil ditambahkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("ip_address_page"))


@app.route("/ip-address/remove", methods=["POST"])
def ip_address_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_address(get_conn(), request.form["id"])
        flash("IP Address dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("ip_address_page"))


# ---------------------------------------------------------------- DHCP

@app.route("/dhcp")
def dhcp_page():
    r = guard()
    if r:
        return r
    conn = get_conn()
    ctx = {"clients": [], "servers": [], "leases": [], "ifaces": []}
    for key, fn in (("clients", mt.list_dhcp_clients), ("servers", mt.list_dhcp_servers),
                    ("leases", mt.list_dhcp_leases)):
        try:
            ctx[key] = fn(conn)
        except mt.MikrotikError as exc:
            flash(str(exc), "danger")
    try:
        ctx["ifaces"] = mt.list_interfaces(conn)
    except mt.MikrotikError:
        pass
    return render_template("dhcp.html", **ctx)


@app.route("/dhcp/client/add", methods=["POST"])
def dhcp_client_add():
    r = guard()
    if r:
        return r
    try:
        mt.add_dhcp_client(get_conn(), request.form["interface"],
                           comment="WAN - Seting MikroTik App")
        flash(f"DHCP Client pada {request.form['interface']} dibuat.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("dhcp_page"))


@app.route("/dhcp/client/remove", methods=["POST"])
def dhcp_client_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_dhcp_client(get_conn(), request.form["id"])
        flash("DHCP Client dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("dhcp_page"))


@app.route("/dhcp/server/setup", methods=["POST"])
def dhcp_server_setup():
    r = guard()
    if r:
        return r
    f = request.form
    try:
        mt.setup_dhcp_server(
            get_conn(),
            interface=f["interface"],
            network=f.get("network", "").strip() or "0.0.0.0/0",
            gateway=f.get("gateway", "").strip(),
            pool_start=f["pool_start"].strip(),
            pool_end=f["pool_end"].strip(),
            dns=f.get("dns", "").strip(),
            lease_time=f.get("lease_time", "00:10:00").strip() or "00:10:00",
        )
        flash(f"DHCP Server pada {f['interface']} berhasil dibuat.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("dhcp_page"))


@app.route("/dhcp/server/remove", methods=["POST"])
def dhcp_server_remove():
    r = guard()
    if r:
        return r
    try:
        with mt.mikrotik_session(get_conn()) as api:
            api.path("/ip/dhcp-server").remove(request.form["id"])
        flash("DHCP Server dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("dhcp_page"))


# ---------------------------------------------------------------- DNS

@app.route("/dns", methods=["GET", "POST"])
def dns_page():
    r = guard()
    if r:
        return r
    conn = get_conn()
    if request.method == "POST":
        try:
            mt.set_dns(conn,
                       request.form.get("primary", ""),
                       request.form.get("secondary", ""),
                       request.form.get("allow_remote") == "on")
            flash("DNS berhasil disimpan.", "success")
        except mt.MikrotikError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("dns_page"))
    try:
        dns = mt.get_dns(conn)
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        dns = {"primary": "", "secondary": "", "allow_remote_http": "no"}
    return render_template("dns.html", dns=dns)


# ---------------------------------------------------------------- Route

@app.route("/route")
def route_page():
    r = guard()
    if r:
        return r
    try:
        routes = mt.list_routes(get_conn())
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        routes = []
    return render_template("route.html", routes=routes)


@app.route("/route/add", methods=["POST"])
def route_add():
    r = guard()
    if r:
        return r
    f = request.form
    try:
        mt.add_route(get_conn(), f.get("dst", "0.0.0.0/0").strip() or "0.0.0.0/0",
                     f["gateway"].strip(), int(f.get("distance", 1) or 1),
                     f.get("comment", "").strip())
        flash("Route ditambahkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("route_page"))


@app.route("/route/remove", methods=["POST"])
def route_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_route(get_conn(), request.form["id"])
        flash("Route dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("route_page"))


# ---------------------------------------------------------------- Firewall

@app.route("/firewall")
def firewall_page():
    r = guard()
    if r:
        return r
    try:
        rules = mt.list_filter_rules(get_conn())
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        rules = []
    return render_template("firewall.html", rules=rules)


@app.route("/firewall/add", methods=["POST"])
def firewall_add():
    r = guard()
    if r:
        return r
    f = request.form
    try:
        mt.add_filter_rule(get_conn(), f["chain"], f["action"],
                           src=f.get("src", "").strip(),
                           dst=f.get("dst", "").strip(),
                           protocol=f.get("protocol", "").strip(),
                           dst_port=f.get("dst_port", "").strip(),
                           conn_state=f.get("conn_state", "").strip(),
                           comment=f.get("comment", "").strip())
        flash("Rule firewall ditambahkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("firewall_page"))


@app.route("/firewall/basic", methods=["POST"])
def firewall_basic():
    r = guard()
    if r:
        return r
    try:
        cmds = mt.apply_basic_firewall(get_conn())
        flash(f"Firewall dasar diterapkan ({len(cmds)} rule).", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("firewall_page"))


@app.route("/firewall/toggle", methods=["POST"])
def firewall_toggle():
    r = guard()
    if r:
        return r
    try:
        mt.toggle_filter_rule(get_conn(), request.form["id"],
                              request.form["disabled"] == "yes")
        flash("Status rule diperbarui.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("firewall_page"))


@app.route("/firewall/remove", methods=["POST"])
def firewall_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_filter_rule(get_conn(), request.form["id"])
        flash("Rule dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("firewall_page"))


# ---------------------------------------------------------------- NAT

@app.route("/nat")
def nat_page():
    r = guard()
    if r:
        return r
    conn = get_conn()
    try:
        rules = mt.list_nat_rules(conn)
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        rules = []
    try:
        ifaces = mt.list_interfaces(conn)
    except mt.MikrotikError:
        ifaces = []
    return render_template("nat.html", rules=rules, interfaces=ifaces)


@app.route("/nat/masquerade", methods=["POST"])
def nat_masquerade():
    r = guard()
    if r:
        return r
    f = request.form
    try:
        mt.add_masquerade(get_conn(), f["src"].strip(), f["out_interface"],
                          comment=f.get("comment", "Internet sharing").strip())
        flash("Rule Masquerade ditambahkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("nat_page"))


@app.route("/nat/portforward", methods=["POST"])
def nat_portforward():
    r = guard()
    if r:
        return r
    f = request.form
    try:
        mt.add_port_forward(get_conn(), f.get("protocol", "tcp").strip() or "tcp",
                            f["dst_port"].strip(), f["to_addr"].strip(),
                            to_port=f.get("to_port", "").strip(),
                            in_interface=f.get("in_interface", "").strip(),
                            comment=f.get("comment", "").strip())
        flash("Port Forwarding ditambahkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("nat_page"))


@app.route("/nat/remove", methods=["POST"])
def nat_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_nat_rule(get_conn(), request.form["id"])
        flash("Rule NAT dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("nat_page"))


# ---------------------------------------------------------------- Queue

@app.route("/queue")
def queue_page():
    r = guard()
    if r:
        return r
    try:
        queues = mt.list_simple_queues(get_conn())
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        queues = []
    return render_template("queue.html", queues=queues)


@app.route("/queue/add", methods=["POST"])
def queue_add():
    r = guard()
    if r:
        return r
    f = request.form
    try:
        mt.add_simple_queue(get_conn(), f["name"].strip(), f["target"].strip(),
                            f["max_limit"].strip(), burst=f.get("burst", "").strip(),
                            comment=f.get("comment", "").strip())
        flash("Simple Queue ditambahkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("queue_page"))


@app.route("/queue/remove", methods=["POST"])
def queue_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_simple_queue(get_conn(), request.form["id"])
        flash("Simple Queue dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("queue_page"))


# ---------------------------------------------------------------- Hotspot

@app.route("/hotspot")
def hotspot_page():
    r = guard()
    if r:
        return r
    try:
        users = mt.list_hotspot_users(get_conn())
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        users = []
    return render_template("hotspot.html", users=users)


@app.route("/hotspot/user/add", methods=["POST"])
def hotspot_user_add():
    r = guard()
    if r:
        return r
    f = request.form
    try:
        mt.add_hotspot_user(get_conn(), f["name"].strip(), f["password"],
                            profile=f.get("profile", "default").strip() or "default",
                            limit_uptime=f.get("limit_uptime", "").strip(),
                            comment=f.get("comment", "").strip())
        flash(f"Hotspot user '{f['name']}' ditambahkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("hotspot_page"))


@app.route("/hotspot/user/remove", methods=["POST"])
def hotspot_user_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_hotspot_user(get_conn(), request.form["id"])
        flash("Hotspot user dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("hotspot_page"))


# ---------------------------------------------------------------- Tools

@app.route("/tools", methods=["GET", "POST"])
def tools_page():
    r = guard()
    if r:
        return r
    results = []
    address = ""
    if request.method == "POST":
        address = request.form.get("address", "").strip()
        try:
            count = int(request.form.get("count", 4) or 4)
            results = mt.ping_test(get_conn(), address, count)
        except mt.MikrotikError as exc:
            flash(str(exc), "danger")
    return render_template("tools.html", results=results, address=address)


# ---------------------------------------------------------------- Export

@app.route("/export")
def export_page():
    r = guard()
    if r:
        return r
    try:
        text = mt.export_config(get_conn())
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        text = ""
    return render_template("export.html", config=text)


# ---------------------------------------------------------------- Load Balance

@app.route("/load-balance")
def load_balance_page():
    r = guard()
    if r:
        return r
    conn = get_conn()
    try:
        ifaces = mt.list_interfaces(conn)
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        ifaces = []
    try:
        status = mt.get_lb_status(conn)
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
        status = {"mangle_count": 0, "route_count": 0, "pcc_active": False,
                  "ecmp_active": False, "route_marked": False, "routes": []}
    try:
        mangles = [m for m in mt.list_mangle_rules(conn)
                   if "lb-app" in str(m.get("comment", ""))]
    except mt.MikrotikError:
        mangles = []
    wan_names = {i.get("name") for i in ifaces}
    steps_done = session.pop("lb_steps", None)
    return render_template("load_balance.html", interfaces=ifaces, status=status,
                           mangles=mangles, steps_done=steps_done)


@app.route("/load-balance/setup", methods=["POST"])
def load_balance_setup():
    r = guard()
    if r:
        return r
    f = request.form
    method = f.get("method", "pcc")
    wans = f.getlist("wan")[:2]
    gw1 = f.get("gateway1", "").strip()
    gw2 = f.get("gateway2", "").strip()
    dst = f.get("dst_address", "0.0.0.0/0").strip() or "0.0.0.0/0"
    try:
        if len(wans) < 2:
            raise mt.MikrotikError("Pilih minimal 2 interface WAN.")
        if not gw1 or not gw2:
            raise mt.MikrotikError("Isi gateway WAN1 dan WAN2 (IP gateway modem/upstream).")
        # Hapus konfigurasi lama agar tidak duplikat
        try:
            mt.remove_lb_config(get_conn())
        except mt.MikrotikError:
            pass
        if method == "pcc":
            steps = mt.setup_per_connection_lb(get_conn(), wans, gw1, gw2, dst)
        else:
            steps = mt.setup_simple_lb(get_conn(), wans, gw1, gw2)
        session["lb_steps"] = steps
        flash("Konfigurasi load balance berhasil diterapkan.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("load_balance_page"))


@app.route("/load-balance/remove", methods=["POST"])
def load_balance_remove():
    r = guard()
    if r:
        return r
    try:
        steps = mt.remove_lb_config(get_conn())
        session["lb_steps"] = steps
        flash("Konfigurasi load balance buatan aplikasi telah dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("load_balance_page"))


@app.route("/load-balance/mangle/remove", methods=["POST"])
def load_balance_mangle_remove():
    r = guard()
    if r:
        return r
    try:
        mt.remove_mangle_rule(get_conn(), request.form["id"])
        flash("Rule mangle dihapus.", "success")
    except mt.MikrotikError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("load_balance_page"))


# ---------------------------------------------------------------- Quick Setup

@app.route("/quick-setup", methods=["GET", "POST"])
def quick_setup():
    r = guard()
    if r:
        return r
    conn = get_conn()
    steps_done = session.pop("qs_steps", None)
    if request.method == "POST":
        mode = request.form.get("mode")
        try:
            if mode == "wan_dhcp":
                mt.quick_wan_dhcp(conn, request.form["interface"])
                session["qs_steps"] = [
                    f"DHCP Client dibuat pada interface {request.form['interface']}. "
                    "Router akan otomatis mendapat IP dari modem/ONT."
                ]
            elif mode == "lan":
                f = request.form
                steps = mt.quick_lan_setup(
                    conn, f["interface"], f["cidr"].strip(),
                    f["pool_start"].strip(), f["pool_end"].strip(),
                    f.get("dns_primary", "8.8.8.8").strip() or "8.8.8.8",
                    f.get("dns_secondary", "1.1.1.1").strip() or "1.1.1.1",
                )
                session["qs_steps"] = steps
            flash("Quick setup selesai dijalankan.", "success")
        except mt.MikrotikError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("quick_setup"))

    try:
        ifaces = mt.list_interfaces(conn)
    except mt.MikrotikError:
        ifaces = []
    return render_template("quick_setup.html", interfaces=ifaces, steps_done=steps_done)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
