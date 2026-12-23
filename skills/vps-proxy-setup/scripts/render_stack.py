#!/usr/bin/env python3
"""Single-source-of-truth renderer for the high-performance 3-node VPS proxy stack.

Deploys (idempotently, preserving secrets/URLs on re-run):
  - Kernel & qdisc tuning (BBR + fq limit 20000 flow_limit 4096 + 2MB UDP buffers + initcwnd 32)
  - Independent nftables UDP port hopping (20000-39999 -> 443)
  - Journald RAM cap + Go GOMEMLIMIT=256MiB hardening
  - Hysteria2 (pure BBR, 60s idle timeout, IPv4/auto outbound, masquerade, UDP/443 ACL)
  - Xray dual-inbound (443/tcp VLESS Vision REALITY + 2053/tcp VLESS XHTTP REALITY)
  - Nginx HTTP/2 + gzip subscription vhost with locally mirrored Shadowrocket RULE-SET + DOMAIN-SET
  - Clash (Mihomo) + Shadowrocket base64 & .conf subscriptions
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import shutil
import subprocess
import urllib.parse as up
import uuid
from pathlib import Path


def detect_default_route() -> tuple[str, str, bool, str]:
    """Return (iface, gateway, onlink, proto) from `ip route show default`."""
    out = subprocess.check_output(["ip", "route", "show", "default"], text=True).strip()
    first = out.splitlines()[0].split()
    gw = first[first.index("via") + 1] if "via" in first else ""
    iface = first[first.index("dev") + 1] if "dev" in first else "eth0"
    onlink = "onlink" in first
    proto = first[first.index("proto") + 1] if "proto" in first else ""
    return iface, gw, onlink, proto


def has_global_ipv6() -> bool:
    try:
        out = subprocess.check_output(["ip", "-6", "route", "show", "default"], text=True).strip()
        return bool(out)
    except Exception:
        return False


def write_owned(path: Path, content: str, mode: int, uid: int = 0, gid: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    os.chown(path, uid, gid)
    path.chmod(mode)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render and apply the 3-node VPS proxy stack")
    parser.add_argument("--ip", required=True, help="Public IPv4 of the VPS")
    parser.add_argument("--name", required=True, help="Human display name, e.g. '六六VPS'")
    parser.add_argument("--prefix", required=True, help="Short lowercase identifier, e.g. '66'")
    parser.add_argument("--domain", default="", help="Optional domain (uses IP cert if omitted)")
    parser.add_argument("--cert-dir", default="", help="Cert directory with fullchain.pem & privkey.pem")
    parser.add_argument("--iface", default="", help="Primary NIC name (auto-detected if omitted)")
    parser.add_argument("--gateway", default="", help="Default IPv4 gateway (auto-detected if omitted)")
    parser.add_argument("--sni", default="www.kernel.org", help="REALITY target & HY2 masquerade host")
    parser.add_argument("--xhttp-port", type=int, default=2053, help="TCP port for VLESS XHTTP REALITY")
    parser.add_argument("--sub-port", type=int, default=8443, help="HTTPS port for Nginx subscription vhost")
    parser.add_argument("--hop-range", default="20000-39999", help="UDP port-hopping range (empty to disable)")
    parser.add_argument("--hop-interval", default="240", help="Mihomo hop-interval in seconds (int for <=v1.19.21 compat; range like '180-300' needs >=v1.19.22)")
    parser.add_argument("--clash-include-xhttp", action="store_true", help="Include XHTTP node in Clash YAML (requires Mihomo >= v1.19.22; omitted by default for <=v1.19.21 compat)")
    parser.add_argument("--direct-ips", default="", help="Comma-separated extra own VPS IPs to route DIRECT")
    parser.add_argument("--brutal-up", default="", help="Optional client Brutal up Mbps (omit for pure BBR)")
    parser.add_argument("--brutal-down", default="", help="Optional client Brutal down Mbps (omit for pure BBR)")
    parser.add_argument("--gomemlimit", default="256MiB", help="Go soft memory limit for hysteria/xray")
    parser.add_argument("--ipv4-only", choices=["auto", "true", "false"], default="auto")
    parser.add_argument("--root-dir", default="", help="Optional staging root for dry-run testing")
    args = parser.parse_args()

    os.umask(0o077)
    root = Path(args.root_dir) if args.root_dir else Path("/")
    is_live = not bool(args.root_dir)

    ip = args.ip.strip()
    server_host = args.domain.strip() or ip
    name = args.name.strip()
    prefix = args.prefix.strip().lower()
    sni = args.sni.strip()
    cert_dir = args.cert_dir.strip() or f"/etc/letsencrypt/live/{server_host}"

    if is_live:
        auto_iface, auto_gw, onlink, proto = detect_default_route()
        iface = args.iface or auto_iface
        gw = args.gateway or auto_gw
    else:
        iface, gw, onlink, proto = args.iface or "eth0", args.gateway or "192.0.2.1", True, "static"

    if args.ipv4_only == "auto":
        ipv4_only = (not has_global_ipv6()) if is_live else True
    else:
        ipv4_only = args.ipv4_only == "true"

    direct_ips = [ip]
    for raw in args.direct_ips.split(","):
        val = raw.strip()
        if val and val not in direct_ips:
            direct_ips.append(val)

    www_gid = 33 if is_live else os.getgid()
    own_uid = 0 if is_live else os.getuid()
    own_gid = 0 if is_live else os.getgid()

    etc_dir = root / "etc" / f"{prefix}vps"
    sub_dir = root / "var/lib" / f"{prefix}-sub"
    etc_dir.mkdir(parents=True, exist_ok=True)
    sub_dir.mkdir(parents=True, exist_ok=True)
    if is_live:
        os.chown(etc_dir, 0, 0)
        etc_dir.chmod(0o700)
        os.chown(sub_dir, 0, www_gid)
        sub_dir.chmod(0o750)

    # 1. Load or generate cryptographic secrets (never regenerated once created)
    secret_path = etc_dir / "secrets.json"
    if secret_path.exists():
        v = json.loads(secret_path.read_text())
    else:
        xray_bin = shutil.which("xray") or "/usr/local/bin/xray"
        if is_live and Path(xray_bin).exists():
            keys = subprocess.check_output([xray_bin, "x25519"], text=True).strip().splitlines()
            kv = {}
            for line in keys:
                if ":" in line:
                    k, val = line.split(":", 1)
                    kv[k.strip().lower().replace(" ", "")] = val.strip()
            priv = kv.get("privatekey") or keys[0].split(":", 1)[1].strip()
            pub = kv.get("publickey") or kv.get("password") or keys[1].split(":", 1)[1].strip()
        else:
            priv = "DRYRUN_PRIVATE_KEY_PLACEHOLDER_43CHARS_AAAA"
            pub = "DRYRUN_PUBLIC_KEY_PLACEHOLDER_43CHARS_BBBBB"
        v = {
            "priv": priv,
            "pub": pub,
            "sid": secrets.token_hex(8),
            "path": "/" + secrets.token_hex(12),
            "uid": str(uuid.uuid4()),
            "pw": secrets.token_urlsafe(30),
            "sr": secrets.token_urlsafe(32),
            "cl": secrets.token_urlsafe(32),
        }
        write_owned(secret_path, json.dumps(v, indent=2) + "\n", 0o600, own_uid, own_gid)

    # 2. Xray dual-inbound config (443/tcp Vision REALITY + xhttp_port/tcp XHTTP REALITY)
    domain_strategy = "UseIPv4" if ipv4_only else "UseIPv4v6"
    xray_cfg = {
        "log": {"loglevel": "warning", "access": "none"},
        "dns": {
            "servers": ["1.1.1.1", "8.8.8.8", "localhost"],
            "queryStrategy": domain_strategy,
            "disableCache": False,
        },
        "inbounds": [
            {
                "tag": "vless-vision",
                "listen": ip,
                "port": 443,
                "protocol": "vless",
                "settings": {
                    "clients": [{"id": v["uid"], "flow": "xtls-rprx-vision"}],
                    "decryption": "none",
                },
                "streamSettings": {
                    "network": "raw",
                    "security": "reality",
                    "realitySettings": {
                        "target": f"{sni}:443",
                        "serverNames": [sni],
                        "privateKey": v["priv"],
                        "shortIds": [v["sid"]],
                    },
                    "sockopt": {
                        "tcpFastOpen": True,
                        "tcpKeepAliveInterval": 30,
                        "tcpNoDelay": True,
                    },
                },
                "sniffing": {
                    "enabled": True,
                    "destOverride": ["http", "tls", "quic"],
                    "routeOnly": True,
                },
            },
            {
                "tag": "vless-xhttp",
                "listen": ip,
                "port": args.xhttp_port,
                "protocol": "vless",
                "settings": {
                    "clients": [{"id": v["uid"]}],
                    "decryption": "none",
                },
                "streamSettings": {
                    "network": "xhttp",
                    "security": "reality",
                    "realitySettings": {
                        "target": f"{sni}:443",
                        "serverNames": [sni],
                        "privateKey": v["priv"],
                        "shortIds": [v["sid"]],
                    },
                    "xhttpSettings": {"path": v["path"], "mode": "auto"},
                    "sockopt": {
                        "tcpFastOpen": True,
                        "tcpKeepAliveInterval": 30,
                        "tcpNoDelay": True,
                    },
                },
                "sniffing": {
                    "enabled": True,
                    "destOverride": ["http", "tls", "quic"],
                    "routeOnly": True,
                },
            },
        ],
        "outbounds": [
            {
                "tag": "direct",
                "protocol": "freedom",
                "streamSettings": {
                    "sockopt": {
                        "domainStrategy": domain_strategy,
                        "tcpFastOpen": True,
                        "tcpKeepAliveInterval": 30,
                        "tcpNoDelay": True,
                    }
                },
            },
            {"tag": "block", "protocol": "blackhole"},
        ],
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [
                {
                    "type": "field",
                    "network": "udp",
                    "port": "443",
                    "outboundTag": "block",
                }
            ],
        },
    }
    write_owned(etc_dir / "xray.json", json.dumps(xray_cfg, indent=2) + "\n", 0o600, own_uid, own_gid)

    # 3. Hysteria2 server config (pure BBR by default; UDP/443 ACL; masquerade)
    use_brutal = bool(args.brutal_up and args.brutal_down)
    hy_bw_block = (
        f"bandwidth:\n  up: {args.brutal_down}\n  down: {args.brutal_up}\n"
        if use_brutal
        else "ignoreClientBandwidth: true\n"
    )
    hy_direct_mode = "4" if ipv4_only else "46"
    hy_yaml = f"""listen: {ip}:443

tls:
  cert: /run/credentials/{prefix}-hy2.service/cert.pem
  key: /run/credentials/{prefix}-hy2.service/key.pem

auth:
  type: password
  password: "{v['pw']}"

{hy_bw_block}
quic:
  initStreamReceiveWindow: 8388608
  maxStreamReceiveWindow: 16777216
  initConnReceiveWindow: 20971520
  maxConnReceiveWindow: 33554432
  maxIdleTimeout: 60s
  maxIncomingStreams: 1024
  disablePathMTUDiscovery: false

udpIdleTimeout: 60s
disableUDP: false

acl:
  inline:
    - reject(all, udp/443)

outbounds:
  - name: direct
    type: direct
    direct:
      mode: {hy_direct_mode}
      fastOpen: false

masquerade:
  type: proxy
  proxy:
    url: https://{sni}/
    rewriteHost: true
"""
    write_owned(etc_dir / "hy.yaml", hy_yaml, 0o600, own_uid, own_gid)

    # 4. Kernel sysctl, journald cap, nftables port-hopping, and persistent net-tune unit
    sysctl_conf = f"""# {name} low-latency & UDP/QUIC zero-drop overrides
net.core.default_qdisc = fq
net.ipv4.tcp_congestion_control = bbr
net.core.rmem_max = 16777216
net.core.wmem_max = 16777216
net.core.rmem_default = 2097152
net.core.wmem_default = 2097152
net.ipv4.tcp_rmem = 4096 131072 16777216
net.ipv4.tcp_wmem = 4096 16384 16777216
net.core.netdev_max_backlog = 8192
net.ipv4.tcp_notsent_lowat = 131072
net.ipv4.tcp_mtu_probing = 1
net.ipv4.udp_rmem_min = 16384
net.ipv4.udp_wmem_min = 16384
net.netfilter.nf_conntrack_udp_timeout = 60
net.netfilter.nf_conntrack_udp_timeout_stream = 180
"""
    write_owned(root / f"etc/sysctl.d/99-zz-{prefix}vps.conf", sysctl_conf, 0o644, own_uid, own_gid)
    write_owned(root / f"etc/modules-load.d/{prefix}-conntrack.conf", "nf_conntrack\n", 0o644, own_uid, own_gid)

    journald_conf = """[Journal]
SystemMaxUse=30M
RuntimeMaxUse=16M
MaxRetentionSec=7day
"""
    write_owned(
        root / f"etc/systemd/journald.conf.d/{prefix}-limit.conf",
        journald_conf,
        0o644,
        own_uid,
        own_gid,
    )

    nft_lines = ""
    if args.hop_range:
        nft_table = f"vps{prefix}_hy2_hop"
        nft_conf = f"""table ip {nft_table} {{
    chain prerouting {{
        type nat hook prerouting priority dstnat; policy accept;
        iifname "{iface}" ip daddr {ip} udp dport {args.hop_range} counter dnat to {ip}:443
    }}
}}
"""
        write_owned(etc_dir / "hy2-hop.nft", nft_conf, 0o600, own_uid, own_gid)
        nft_lines = (
            f"nft delete table ip {nft_table} 2>/dev/null || true\n"
            f"nft -f /etc/{prefix}vps/hy2-hop.nft\n"
        )

    proto_flag = f" proto {proto}" if proto else ""
    onlink_flag = " onlink" if onlink else ""
    route_cmd = (
        f"ip route replace default via {gw} dev {iface}{proto_flag}{onlink_flag} initcwnd 32 initrwnd 32 || true"
        if gw
        else "# default gateway not set"
    )
    net_tune_sh = f"""#!/bin/bash
set -euo pipefail
modprobe nf_conntrack 2>/dev/null || true
sysctl -p /etc/sysctl.d/99-zz-{prefix}vps.conf >/dev/null
tc qdisc del dev {iface} root 2>/dev/null || true
tc qdisc add dev {iface} root fq limit 20000 flow_limit 4096
{route_cmd}
{nft_lines}"""
    write_owned(root / f"usr/local/sbin/{prefix}-net-tune.sh", net_tune_sh, 0o755, own_uid, own_gid)

    net_tune_unit = f"""[Unit]
Description={name} persistent fq qdisc, initcwnd, sysctl, and HY2 port-hopping
After=network-online.target nokvm-tune.service ufw.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/{prefix}-net-tune.sh
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""
    write_owned(
        root / f"etc/systemd/system/{prefix}-net-tune.service",
        net_tune_unit,
        0o644,
        own_uid,
        own_gid,
    )

    # 5. Systemd units for HY2 and Xray
    hy_unit = f"""[Unit]
Description={name} Hysteria2
After=network-online.target {prefix}-net-tune.service
Wants=network-online.target

[Service]
DynamicUser=yes
User=svc-{prefix}-hy2
Environment=GOMEMLIMIT={args.gomemlimit}
LoadCredential=hy.yaml:/etc/{prefix}vps/hy.yaml
LoadCredential=key.pem:{cert_dir}/privkey.pem
LoadCredential=cert.pem:{cert_dir}/fullchain.pem
ExecStart=/usr/local/bin/hysteria server --disable-update-check -l warn -c %d/hy.yaml
Restart=on-failure
RestartSec=3
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict
LimitNOFILE=65536
IPAddressDeny=localhost link-local 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 fc00::/7
IPAddressAllow=127.0.0.53/32 127.0.0.54/32

[Install]
WantedBy=multi-user.target
"""
    write_owned(root / f"etc/systemd/system/{prefix}-hy2.service", hy_unit, 0o644, own_uid, own_gid)

    xray_unit = f"""[Unit]
Description={name} Xray
After=network-online.target {prefix}-net-tune.service
Wants=network-online.target

[Service]
DynamicUser=yes
User=svc-{prefix}-xray
Environment=GOMEMLIMIT={args.gomemlimit}
LoadCredential=xray.json:/etc/{prefix}vps/xray.json
ExecStart=/usr/local/bin/xray run -c %d/xray.json
Restart=on-failure
RestartSec=3
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict
LimitNOFILE=65536
IPAddressDeny=localhost link-local 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 fc00::/7
IPAddressAllow=127.0.0.53/32 127.0.0.54/32

[Install]
WantedBy=multi-user.target
"""
    write_owned(root / f"etc/systemd/system/{prefix}-xray.service", xray_unit, 0o644, own_uid, own_gid)

    # 6. Shadowrocket local rule-set mirror script + weekly timer
    update_rules_sh = f"""#!/bin/bash
set -euo pipefail
fetch_rule() {{
  local url="$1"
  local dest="$2"
  local tmp="${{dest}}.tmp"
  if curl -fsSL --max-time 25 "$url" -o "$tmp" && [ -s "$tmp" ] && [ "$(wc -l < "$tmp")" -gt 30 ]; then
    chown root:www-data "$tmp"
    chmod 640 "$tmp"
    mv "$tmp" "$dest"
  else
    rm -f "$tmp"
    return 1
  fi
}}
BASE="https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Shadowrocket"
fetch_rule "$BASE/AdvertisingLite/AdvertisingLite.list" "/var/lib/{prefix}-sub/rules-ads.list"
fetch_rule "$BASE/AdvertisingLite/AdvertisingLite_Domain.list" "/var/lib/{prefix}-sub/rules-ads-domain.list"
fetch_rule "$BASE/China/China.list" "/var/lib/{prefix}-sub/rules-cn.list"
fetch_rule "$BASE/China/China_Domain.list" "/var/lib/{prefix}-sub/rules-cn-domain.list"
"""
    write_owned(root / f"usr/local/sbin/{prefix}-update-rules.sh", update_rules_sh, 0o755, own_uid, own_gid)

    rules_svc = f"""[Unit]
Description=Update mirrored Shadowrocket rule-sets for {name}
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/{prefix}-update-rules.sh
"""
    rules_timer = f"""[Unit]
Description=Weekly update of mirrored Shadowrocket rule-sets for {name}

[Timer]
OnCalendar=weekly
RandomizedDelaySec=3600
Persistent=true

[Install]
WantedBy=timers.target
"""
    write_owned(root / f"etc/systemd/system/{prefix}-rules-update.service", rules_svc, 0o644, own_uid, own_gid)
    write_owned(root / f"etc/systemd/system/{prefix}-rules-update.timer", rules_timer, 0o644, own_uid, own_gid)

    # 7. Clash & Shadowrocket subscriptions
    hname = f"{name} · HY2"
    vname = f"{name} · VLESS Vision REALITY"
    xname = f"{name} · VLESS REALITY XHTTP"

    hy_qs = {"insecure": "0", "sni": server_host, "keepalive": "15"}
    if args.hop_range:
        hy_qs["mport"] = args.hop_range
    hy_uri = f"hysteria2://{v['pw']}@{server_host}:443/?{up.urlencode(hy_qs)}#" + up.quote(hname)

    vision_qs = up.urlencode(
        dict(
            encryption="none",
            flow="xtls-rprx-vision",
            security="reality",
            sni=sni,
            fp="chrome",
            pbk=v["pub"],
            sid=v["sid"],
            type="tcp",
            headerType="none",
        )
    )
    vision_uri = f"vless://{v['uid']}@{server_host}:443?{vision_qs}#" + up.quote(vname)

    xhttp_qs = up.urlencode(
        dict(
            encryption="none",
            security="reality",
            sni=sni,
            fp="chrome",
            pbk=v["pub"],
            sid=v["sid"],
            type="xhttp",
            host=sni,
            path=v["path"],
            mode="stream-one",
            alpn="h2",
        )
    )
    xhttp_uri = f"vless://{v['uid']}@{server_host}:{args.xhttp_port}?{xhttp_qs}#" + up.quote(xname)

    shadow_b64 = base64.b64encode((hy_uri + "\n" + vision_uri + "\n" + xhttp_uri + "\n").encode()).decode()
    write_owned(sub_dir / "shadow", shadow_b64, 0o640, own_uid, www_gid)

    clash_hy_extra = ""
    if args.hop_range:
        hop_val = args.hop_interval if args.hop_interval.isdigit() else f'"{args.hop_interval}"'
        clash_hy_extra += f'    ports: "{args.hop_range}"\n    hop-interval: {hop_val}\n'
    if use_brutal:
        clash_hy_extra += f'    up: "{args.brutal_up}"\n    down: "{args.brutal_down}"\n'

    clash_xhttp_proxy = ""
    clash_xhttp_member = ""
    if args.clash_include_xhttp:
        clash_xhttp_proxy = f"""  - name: "{xname}"
    type: vless
    server: {server_host}
    port: {args.xhttp_port}
    uuid: "{v['uid']}"
    tls: true
    udp: true
    network: xhttp
    servername: {sni}
    client-fingerprint: chrome
    alpn: [h2]
    packet-encoding: xudp
    reality-opts:
      support-x25519mlkem768: true
      public-key: "{v['pub']}"
      short-id: "{v['sid']}"
    xhttp-opts:
      host: {sni}
      mode: stream-one
      path: "{v['path']}"
"""
        clash_xhttp_member = f'      - "{xname}"\n'

    vps_direct_clash = "\n".join(f"  - IP-CIDR,{addr}/32,DIRECT,no-resolve" for addr in direct_ips)
    vps_direct_sr = "\n".join(f"IP-CIDR,{addr}/32,DIRECT,no-resolve" for addr in direct_ips)
    skip_proxy_ips = ",".join(direct_ips)

    clash_yaml = f"""mode: rule
allow-lan: false
log-level: warning
unified-delay: true
tcp-concurrent: true
find-process-mode: off
keep-alive-interval: 15
keep-alive-idle: 15
geo-auto-update: true
geo-update-interval: 168

dns:
  enable: true
  ipv6: false
  respect-rules: true
  cache-algorithm: arc
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
  fake-ip-filter:
    - "*.lan"
    - "*.local"
    - "*.arpa"
    - "localhost.ptlogin2.qq.com"
    - "localhost.sec.qq.com"
    - "time.*.com"
    - "time.*.gov"
    - "time.*.apple.com"
    - "ntp.*.com"
    - "+.pool.ntp.org"
    - "+.stun.*.*"
    - "+.stun.*.*.*"
    - "+.msftconnecttest.com"
    - "+.msftncsi.com"
    - "+.push.apple.com"
    - "geosite:private"
    - "geosite:cn"
  default-nameserver:
    - 223.5.5.5
    - 119.29.29.29
  proxy-server-nameserver:
    - https://223.5.5.5/dns-query
    - https://1.12.12.12/dns-query
  direct-nameserver:
    - https://223.5.5.5/dns-query
    - https://1.12.12.12/dns-query
  nameserver-policy:
    "geosite:private,cn,apple-cn":
      - https://223.5.5.5/dns-query
      - https://1.12.12.12/dns-query
    "+.modelscope.cn":
      - https://223.5.5.5/dns-query
      - https://1.12.12.12/dns-query
  nameserver:
    - https://1.1.1.1/dns-query
    - https://8.8.8.8/dns-query

proxies:
  - name: "{hname}"
    type: hysteria2
    server: {server_host}
    port: 443
{clash_hy_extra}    password: "{v['pw']}"
    sni: {server_host}
    alpn: [h3]
    skip-cert-verify: false
    udp: true
  - name: "{vname}"
    type: vless
    server: {server_host}
    port: 443
    uuid: "{v['uid']}"
    flow: xtls-rprx-vision
    tls: true
    udp: true
    network: tcp
    servername: {sni}
    client-fingerprint: chrome
    packet-encoding: xudp
    reality-opts:
      support-x25519mlkem768: true
      public-key: "{v['pub']}"
      short-id: "{v['sid']}"
{clash_xhttp_proxy}
proxy-groups:
  - name: {name}
    type: select
    proxies:
      - 故障转移
      - "{hname}"
      - "{vname}"
{clash_xhttp_member}  - name: 故障转移
    type: fallback
    url: https://www.gstatic.com/generate_204
    expected-status: 204
    interval: 30
    timeout: 2000
    lazy: false
    proxies:
      - "{hname}"
      - "{vname}"
{clash_xhttp_member}

rules:
  - AND,((NETWORK,UDP),(DST-PORT,443)),REJECT
{vps_direct_clash}
  - GEOSITE,private,DIRECT
  - IP-CIDR,127.0.0.0/8,DIRECT,no-resolve
  - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve
  - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve
  - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve
  - IP-CIDR,169.254.0.0/16,DIRECT,no-resolve
  - DOMAIN-SUFFIX,mmstat.com,REJECT
  - DOMAIN-SUFFIX,browser.events.data.microsoft.com,REJECT
  - GEOSITE,category-ads-all,REJECT
  - DOMAIN-SUFFIX,modelscope.cn,DIRECT
  - GEOSITE,apple-cn,DIRECT
  - GEOSITE,cn,DIRECT
  - DOMAIN-SUFFIX,cn,DIRECT
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,{name}
"""
    write_owned(sub_dir / "clash", clash_yaml, 0o640, own_uid, www_gid)

    sub_base = f"https://{server_host}:{args.sub_port}"
    shadow_conf = f"""#!name={name} 故障转移
[General]
bypass-system = true
skip-proxy = 127.0.0.1,localhost,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,{skip_proxy_ips}

[Proxy Group]
{name}故障转移 = fallback,{hname},{vname},{xname},interval=30,timeout=2,url=https://www.gstatic.com/generate_204

[Rule]
AND,((PROTOCOL,UDP),(DEST-PORT,443)),REJECT
{vps_direct_sr}
IP-CIDR,127.0.0.0/8,DIRECT,no-resolve
IP-CIDR,10.0.0.0/8,DIRECT,no-resolve
IP-CIDR,172.16.0.0/12,DIRECT,no-resolve
IP-CIDR,192.168.0.0/16,DIRECT,no-resolve
IP-CIDR,169.254.0.0/16,DIRECT,no-resolve
DOMAIN-SUFFIX,mmstat.com,REJECT
DOMAIN-SUFFIX,browser.events.data.microsoft.com,REJECT
DOMAIN-SET,{sub_base}/{v['sr']}-ads-domain.list,REJECT
RULE-SET,{sub_base}/{v['sr']}-ads.list,REJECT
DOMAIN-SUFFIX,modelscope.cn,DIRECT
DOMAIN-SET,{sub_base}/{v['sr']}-cn-domain.list,DIRECT
RULE-SET,{sub_base}/{v['sr']}-cn.list,DIRECT
DOMAIN-SUFFIX,cn,DIRECT
GEOIP,CN,DIRECT,no-resolve
FINAL,{name}故障转移
"""
    write_owned(sub_dir / "shadow.conf", shadow_conf, 0o640, own_uid, www_gid)

    # 8. Nginx HTTP/2 + gzip subscription vhost (Nginx <1.25 vs >=1.25 compatible)
    nginx_listen = f"listen {ip}:{args.sub_port} ssl http2;"
    nginx_http2_line = ""
    if is_live and shutil.which("nginx"):
        ver_out = subprocess.run(["nginx", "-v"], capture_output=True, text=True)
        ver_str = (ver_out.stderr or ver_out.stdout or "").strip()
        if "/" in ver_str:
            parts = ver_str.split("/", 1)[1].split()[0].split(".")
            if len(parts) >= 2 and (int(parts[0]), int(parts[1])) >= (1, 25):
                nginx_listen = f"listen {ip}:{args.sub_port} ssl;"
                nginx_http2_line = "\n  http2 on;"
    title_b64 = base64.b64encode(name.encode()).decode()
    nginx_conf = f"""server {{
  {nginx_listen}{nginx_http2_line}
  server_name {server_host};
  ssl_certificate {cert_dir}/fullchain.pem;
  ssl_certificate_key {cert_dir}/privkey.pem;
  ssl_protocols TLSv1.2 TLSv1.3;
  ssl_session_cache shared:SUBSSL:2m;
  ssl_session_timeout 1d;
  gzip on;
  gzip_types text/plain application/x-yaml;
  access_log off;
  error_log /dev/null crit;
  default_type text/plain;
  add_header Cache-Control "private, no-store";
  add_header Profile-Update-Interval "24";
  add_header Profile-Title "base64:{title_b64}";
  location = /{v['sr']} {{ alias /var/lib/{prefix}-sub/shadow; }}
  location = /{v['sr']}.conf {{ alias /var/lib/{prefix}-sub/shadow.conf; }}
  location = /{v['sr']}-ads.list {{ alias /var/lib/{prefix}-sub/rules-ads.list; }}
  location = /{v['sr']}-ads-domain.list {{ alias /var/lib/{prefix}-sub/rules-ads-domain.list; }}
  location = /{v['sr']}-cn.list {{ alias /var/lib/{prefix}-sub/rules-cn.list; }}
  location = /{v['sr']}-cn-domain.list {{ alias /var/lib/{prefix}-sub/rules-cn-domain.list; }}
  location = /{v['cl']}.yaml {{ alias /var/lib/{prefix}-sub/clash; }}
  location / {{ return 404; }}
}}
"""
    write_owned(root / f"etc/nginx/sites-enabled/{prefix}-sub", nginx_conf, 0o600, own_uid, own_gid)

    links = (
        f"Shadowrocket 节点订阅: {sub_base}/{v['sr']}\n"
        f"Clash (Mihomo) 订阅:  {sub_base}/{v['cl']}.yaml\n"
        f"Shadowrocket 规则配置: {sub_base}/{v['sr']}.conf\n"
    )
    write_owned(etc_dir / "links", links, 0o600, own_uid, own_gid)
    print(links.strip())


if __name__ == "__main__":
    main()
