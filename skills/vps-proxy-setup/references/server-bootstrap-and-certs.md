# 新 VPS 初始化、二进制安装、Let's Encrypt IP 证书与排障速查

## 1. 本地 SSH 免密配置与引导

当用户仅给出新机 IP（及可选端口/用户）时，按本机实际情况灵活打通免密登录：

1. **检查与选钥**：查看 `~/.ssh/` 现有公钥与 `~/.ssh/config` 命名习惯（**严禁读取或打印私钥内容**）。优先沿用已有 ed25519 密钥（如 `~/.ssh/vps_ed25519` 或 `~/.ssh/id_ed25519`）；若本机尚无合适密钥或用户希望单独隔离，则先生成一把：
   ```bash
   ssh-keygen -t ed25519 -f ~/.ssh/<key_name> -C "<alias>" -N ""
   ```
2. **写入 `~/.ssh/config` 别名**（按实际端口与用户填写，避免覆盖已有条目）：
   ```sshconfig
   Host <alias>
       HostName <VPS_IP>
       Port <SSH_PORT>
       User <SSH_USER>
       IdentityFile ~/.ssh/<key_name>
       IdentitiesOnly yes
   ```
3. **试探与引导授权**：
   - 先执行 `ssh -o BatchMode=yes -o ConnectTimeout=5 <alias> true` 试探是否已免密连通。
   - 若返回 `Permission denied`，给出按实际公钥、端口（22 端口可省去 `-p`）、用户和 IP 拼好的命令，请用户在本机终端执行一次输入密码推送公钥：
     ```bash
     ssh-copy-id -i ~/.ssh/<key_name>.pub -p <SSH_PORT> <SSH_USER>@<VPS_IP>
     ```
   - 如用户偏好在云厂商面板粘贴公钥，直接输出对应 `.pub` 公钥内容即可；用户确认完成后再次非交互验证 `ssh -o BatchMode=yes <alias> "uname -a"` 即可进入后续部署。

---

## 2. 安装基础依赖、Xray 与 Hysteria2（Ubuntu / Debian）

```bash
apt-get update && apt-get install -y curl unzip nginx ufw nftables iproute2 python3 python3-venv dnsutils

# 安装最新版 Xray-core（linux/amd64；ARM 机改为 arm64-v8a）
mkdir -p /root/proxy-install && cd /root/proxy-install
curl -fsSL -o xray.zip "https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip"
unzip -oq xray.zip -d x
install -m 755 x/xray /usr/local/bin/xray

# 安装最新版 Hysteria2
curl -fsSL -o hysteria "https://github.com/apernet/hysteria/releases/latest/download/hysteria-linux-amd64"
install -m 755 hysteria /usr/local/bin/hysteria

xray version && hysteria version
```

---

## 3. 签发 Let's Encrypt 6 天短期 IP 证书（免域名、免 skip-cert-verify）

若没有绑定域名，Let's Encrypt 已支持通过 `shortlived` profile 签发公网 IP 证书（ECDSA，有效期 6 天，自动续期）。

### 3.1 配好 80 端口 ACME Webroot Nginx
```bash
mkdir -p /var/www/<prefix>-acme
rm -f /etc/nginx/sites-enabled/default
cat > /etc/nginx/sites-enabled/<prefix>-acme <<'EOF'
server {
  listen 80 default_server;
  server_name _;
  access_log off;
  location ^~ /.well-known/acme-challenge/ { root /var/www/<prefix>-acme; }
  location / { return 404; }
}
EOF
nginx -t && systemctl reload nginx
```

### 3.2 放行防火墙端口
```bash
ufw allow 22/tcp comment "SSH"
ufw allow 80/tcp comment "ACME HTTP-01"
ufw allow 443/tcp comment "Xray VLESS Vision REALITY"
ufw allow 443/udp comment "Hysteria2"
ufw allow 2053/tcp comment "Xray VLESS XHTTP REALITY"
ufw allow 8443/tcp comment "Subscription HTTPS"
ufw allow 20000:39999/udp comment "HY2 Port Hopping"
ufw --force enable
```

### 3.3 独立 venv 安装最新 Certbot 并签发 IP 证书
```bash
python3 -m venv /opt/<prefix>-certbot
/opt/<prefix>-certbot/bin/pip install --upgrade pip certbot

/opt/<prefix>-certbot/bin/certbot certonly \
  --webroot -w /var/www/<prefix>-acme \
  --ip-address "<VPS_IP>" \
  --preferred-profile shortlived \
  --key-type ecdsa \
  --non-interactive --agree-tos --register-unsafely-without-email
```
*(若使用自有域名，把 `--ip-address "<VPS_IP>" --preferred-profile shortlived` 替换为 `-d <DOMAIN>` 即可。)*

### 3.4 证书续期 deploy-hook 与每日两次续期 Timer（关键！）
`LoadCredential` 只在服务启动时复制证书，**续期后必须 reload Nginx 且 `try-restart` HY2**：
```bash
mkdir -p /etc/letsencrypt/renewal-hooks/deploy
cat > /etc/letsencrypt/renewal-hooks/deploy/<prefix>-load-cert <<'EOF'
#!/bin/sh
set -eu
test "$RENEWED_LINEAGE" = "/etc/letsencrypt/live/<VPS_IP_OR_DOMAIN>" || exit 0
nginx -t
systemctl reload nginx
systemctl try-restart <prefix>-hy2.service
EOF
chmod 750 /etc/letsencrypt/renewal-hooks/deploy/<prefix>-load-cert

cat > /etc/systemd/system/<prefix>-cert-renew.service <<'EOF'
[Unit]
Description=Renew VPS TLS certificate
After=network-online.target nginx.service

[Service]
Type=oneshot
ExecStart=/opt/<prefix>-certbot/bin/certbot renew -q
EOF

cat > /etc/systemd/system/<prefix>-cert-renew.timer <<'EOF'
[Unit]
Description=Check for VPS TLS certificate renewal twice daily

[Timer]
OnCalendar=*-*-* 02,14:10:00
RandomizedDelaySec=1200
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload && systemctl enable --now <prefix>-cert-renew.timer
```

---

## 4. 新机上线前必做的两项前置探测

### 4.1 选出最佳 Reality 伪装目标（在 VPS 上执行）
目标标准：**距 VPS < 2ms + TLS 1.3 + ALPN h2 + X25519MLKEM768**（禁用 `www.apple.com`）：
```bash
for host in www.kernel.org www.microsoft.com www.nvidia.com addons.mozilla.org www.shopify.com; do
  printf "%-22s: " "$host"
  rtt=$(ping -c 3 -i 0.2 -W 2 "$host" 2>/dev/null | awk -F'/' 'END{print $5"ms"}')
  out=$(openssl s_client -connect "$host:443" -servername "$host" -alpn h2 -groups X25519MLKEM768:X25519 </dev/null 2>/dev/null)
  grp=$(echo "$out" | grep -iE "Negotiated TLS1.3 group|Server Temp Key" | head -n1 | xargs)
  alpn=$(echo "$out" | grep "ALPN protocol:" | head -n1 | xargs)
  echo "$rtt | $grp | $alpn"
done
```

### 4.2 探测高位 UDP 与 `2053/tcp` 未被机房上游拦截
启动远端临时监听后，从本机直连发送 UDP `25678`/`35678` 与 TCP `2053` 验证回包；若机房屏蔽高位 UDP，则调用 `render_stack.py` 时传 `--hop-range ""` 关闭端口跳跃。

---

## 5. 上线后与卡顿排障黄金体检命令

```bash
# 1. 核对 qdisc 确认为 fq limit 20000p flow_limit 4096p，无 maxrate，dropped 0
tc -s qdisc show dev eth0

# 2. 核对 UDP 收发缓冲与 TCP 重传（压测前后 UdpRcvbufErrors / UdpSndbufErrors 增量必须为 0）
nstat -az UdpInDatagrams UdpOutDatagrams UdpRcvbufErrors UdpSndbufErrors TcpOutSegs TcpRetransSegs

# 3. 核对 HY2 socket 缓冲区（监听 16MB，出站 2MB，d0 零丢包）
ss -uampn | grep -A1 hysteria | head -n 16

# 4. 核对端口跳跃 nftables 命中计数
nft list table ip vps<prefix>_hy2_hop

# 5. 核对所有服务与定时器运行态 + 内存（journald 应 < 30MB）
systemctl is-active <prefix>-net-tune <prefix>-hy2 <prefix>-xray nginx <prefix>-cert-renew.timer <prefix>-rules-update.timer
ps -eo pid,user,%cpu,%mem,rss,cmd | grep -E "hysteria|xray|nginx|systemd-journal" | grep -v grep

# 6. 核对 7 个订阅与规则镜像端点全部 HTTP/2 200
# curl -fsS --http2 --compressed -o /dev/null -w "HTTP/%{http_version} %{http_code} %{size_download}B\n" <URL>
```
