---
name: vps-proxy-setup
description: >-
  从零在一台新 Linux VPS 上搭建或深度优化高性能三节点代理订阅（Hysteria2 端口跳跃纯 BBR + VLESS Vision REALITY + VLESS XHTTP REALITY），并配齐零 DNS 泄露的 Clash Verge (Mihomo) 与 Shadowrocket 订阅、本地托管规则镜像、Linux fq/BBR 内核调优与 macOS Clash Verge 本地配置。
  当用户提到新买/新拿到一台 VPS 要配置免密登录并搭梯子/搭节点/做订阅、给出新机 IP 和端口要求搭建代理、优化现有 VPS 代理速度/稳定性/YouTube 4K 卡顿、配置 Hysteria2 / VLESS REALITY / Clash Verge / Shadowrocket 订阅、或者排查代理丢包/断连/DNS 泄露时，必须优先使用本 skill。
---

# VPS 高性能三节点代理与订阅全栈搭建指南（vps-proxy-setup）

本 skill 沉淀了经实测验证的 **单机多协议三节点代理 + 零丢包内核调优 + 防 DNS 泄露订阅 + macOS Clash Verge 本地提速** 完整工程蓝图。目标：拿到一台全新 Ubuntu/Debian VPS 后，一次搭出 **YouTube 4K 秒开丝滑拖进度条、零 UDP 丢包、30 秒自动故障转移、零外部规则单点、重启不丢失配置** 的生产级订阅。

## 目录与配套资源

- **单一事实源生成器**：[scripts/render_stack.py](./scripts/render_stack.py)（在 VPS 上运行，一键渲染 `hy.yaml`、`xray.json`、`clash`、`shadow`、`shadow.conf`、Nginx HTTP/2 vhost、systemd units 与 `net-tune` 脚本，零硬编码密钥）
- **新机初始化与 IP 证书指南**：[references/server-bootstrap-and-certs.md](./references/server-bootstrap-and-certs.md)（SSH 密钥、Xray/Hysteria2 安装、Let's Encrypt 6 天短期 IP 证书 + 自动续期钩子、防火墙与常用排障命令）
- **macOS Clash Verge 与浏览器本地调优**：[references/clash-verge-local.md](./references/clash-verge-local.md)（TUN MTU 9000 / 系统代理 +51% 实测提速、全局 `Script.js` 规范、Chrome QUIC 开关、无损隔离验证法）

---

## 一、核心架构（三节点 + 双核单进程）

在一台 1 核 1G 小内存 VPS 上，只运行 **2 个极简低权守护进程**（`DynamicUser=yes` + `LoadCredential` + `GOMEMLIMIT=256MiB`）加 Nginx 静态订阅服务：

| 顺序 | 节点名 | 协议与端口 | 定位与特点 |
| :--- | :--- | :--- | :--- |
| **主用** | `<名称> · HY2` | Hysteria2 (`UDP 20000-39999 → 443` 端口跳跃) | 纯 BBR 拥塞控制（不盲填 Brutal），高丢包链路吞吐最高（实测可达 TCP 2 倍） |
| **高速主备** | `<名称> · VLESS Vision REALITY` | Xray `VLESS + raw TCP + xtls-rprx-vision + REALITY` (`443/tcp`) | XTLS 零拷贝直通（省 50%+ CPU），UDP 被限速时的最佳主力 TCP，Shadowrocket 兼容性极佳 |
| **兜底备线** | `<名称> · VLESS REALITY XHTTP` | Xray `VLESS + xhttp (stream-one, h2) + REALITY` (`2053/tcp`) | 与 Vision 共用同一个 Xray 进程，零额外内存，Shadowrocket 默认包含；Clash 订阅默认省略以兼容旧版 Mihomo (`<= v1.19.21`)，新内核可按需开启 |

- **故障转移组**：`type: fallback`，`interval: 30`、`timeout: 2000`、`expected-status: 204`、`lazy: false`（严禁设 `300s` 导致 5 分钟断网黑洞）。
- **证书策略**：无域名优先申请 **Let's Encrypt 6 天短期 IP 证书**（`--preferred-profile shortlived`，HTTP-01 on `80/tcp`）+ `certbot` deploy-hook 自动 reload Nginx 并 `try-restart` HY2，实现全链路 `skip-cert-verify: false`；若有自有域名则改用常规 ACME 域名证书。

---

## 二、不可违背的工程铁律（血泪实测结论）

每条规则都对应真实踩坑与实测数据，部署或优化任何新 VPS 时**绝不要凭感觉回退**：

1. **`fq` 队列必须显式设 `flow_limit 4096`（严禁裸挂 `fq`！）**
   - Linux `sch_fq` 默认 `flow_limit` 仅 `100p`（100 个包）。Hysteria2 把全部流量复用在 **1 条 UDP 4 元组流** 中，4K 突发瞬间超 100 包会被 `fq` 直接尾丢（`flows_plimit` 飙升、`UdpSndbufErrors` 暴涨数千），导致 YouTube 4K 疯狂转圈！
   - 正确命令：先 `del` 再 `add`（`tc qdisc replace` 会残留历史 `maxrate` 参数！）：
     ```bash
     tc qdisc del dev <iface> root 2>/dev/null || true
     tc qdisc add dev <iface> root fq limit 20000 flow_limit 4096
     ```
   - 必须放到 `systemd` 开机脚本（`After=network-online.target ufw.service`，若宿主机有 `nokvm-tune.service` 等也要排在其后），因为 sysctl `default_qdisc = fq` 不会自动替换已启动网卡的 `pfifo_fast`。

2. **全链路屏蔽 `UDP/443`（QUIC），让 YouTube 4K 走 HY2 可靠流**
   - Hysteria2 转发 TCP 走**可靠 QUIC 流**（带 BBR 与快速重传，跨境 2.5% 抖动下仍可跑满 90~120 Mbps）；转发 UDP 走**不可靠 RFC 9221 数据报**（无重传 + 双层 QUIC MTU 分片），导致 Chrome YouTube `h3` 掉到 **5 Mbps** 拖进度条卡 4 秒，而强制回退 TCP 走 HY2 可靠流实测飙到 **120 Mbps**、0.85s 4K 秒开！
   - 必须**客户端 + 服务端同步屏蔽**（客户端 0ms 本地拦截省去 160ms 往返，服务端作为漏网安全网）：
     - Clash 规则第 1 条：`AND,((NETWORK,UDP),(DST-PORT,443)),REJECT`
     - Shadowrocket 规则第 1 条：`AND,((PROTOCOL,UDP),(DEST-PORT,443)),REJECT`
     - HY2 服务端：`acl: inline: ["reject(all, udp/443)"]`
     - Xray 服务端：`routing` 拦截 `network: udp, port: "443"` → `block`

3. **Hysteria2 端口跳跃间隔默认用整数 `240`（兼容全部 Mihomo 内核），默认纯 BBR 不盲开 Brutal**
   - 除非用户明确知道并固定使用某条恒定带宽宽带，否则服务端设 `ignoreClientBandwidth: true`、客户端不写 `up`/`down`，走纯 QUIC BBR（切 Wi-Fi / 5G 永不自残丢包）。
   - `hop-interval` 设 **整数 `240`**（4 分钟，不要写 `"20-40"`，实测太频繁会导致 4K 拖进度条撞上路径迁移抖动 `+260ms`；也不要在通用/多人订阅里写 `"180-300"` 区间字符串，Mihomo `<= v1.19.21` 会直接报 `cannot parse 'hop-interval' as int` 校验失败）。仅在确认全部客户端为 `Mihomo >= v1.19.22` 时可按需传 `--hop-interval "180-300"`。
   - 端口跳跃使用独立 nftables 表 `table ip vps<prefix>_hy2_hop`（以字母开头避免数字前缀触发 `nft` 语法错误，`dnat to <ip>:443` + `counter`），不污染 UFW 规则且重载不丢。**写入订阅前必须先从本机实测高端口 UDP 和 XHTTP TCP 端口未被机房上游防火墙封禁。**

4. **UDP 默认缓冲、小内存保护与单栈 IPv4 避坑**
   - 必须显式设 `net.core.rmem_max = 16777216`、`net.core.wmem_max = 16777216`、`net.core.rmem_default = 2097152`、`net.core.wmem_default = 2097152`（部分镜像默认上限仅 208 KB，会导致 HY2 缓冲区被内核静默截断而狂丢包），并在 `sysctl -p` 前前置 `modprobe nf_conntrack`。
   - `net.ipv4.tcp_notsent_lowat = 131072`、`net.ipv4.tcp_mtu_probing = 1`、`net.netfilter.nf_conntrack_udp_timeout = 60`、`nf_conntrack_udp_timeout_stream = 180`、默认路由 `initcwnd 32 initrwnd 32`。
   - 检查 `ip -6 route`：若 VPS 无公网 IPv6，HY2 设 `outbounds.direct.mode: 4`（`fastOpen: false` 防 CDN TFO 异常），Xray 设 `domainStrategy: "UseIPv4"` + 内置缓存 DNS `["1.1.1.1", "8.8.8.8", "localhost"]`。
   - 1 GB 及以下小鸡必须限制 `systemd-journald`（`SystemMaxUse=30M`, `RuntimeMaxUse=16M`）、HY2 加 `-l warn`、Go 服务加 `GOMEMLIMIT=256MiB`（若为 512 MB 小内存无 Swap 机器，应加 `256M zram` 并将 `--gomemlimit` 收紧至 `128MiB`）。

5. **Clash 与 Shadowrocket 客户端避坑（含 Mihomo 版本兼容）**
   - **Mihomo 内核版本兼容铁律（给他人分享订阅时必守）**：
     - `hop-interval` 默认输出 **YAML 整数 `240`**（`Mihomo <= v1.19.21`，如 Clash Verge `v2.4.7` 内置内核，不支持 `"180-300"` 字符串区间）；
     - `network: xhttp` 直到 **`Mihomo v1.19.22`** 才新增支持。因此 `render_stack.py` **默认仅在 Clash 订阅输出 `HY2` + `VLESS Vision REALITY` 双节点**（服务端 `2053/tcp` XHTTP 与 Shadowrocket 三节点照常保留），确保 `Mihomo v1.19.9 ~ v1.19.21` 与最新版均可零报错导入；若确认全部 Clash 客户端均已升级 `>= v1.19.22`，再加 `--clash-include-xhttp` 输出三节点 Clash 订阅。
     - `reality-opts.support-x25519mlkem768: true` 需 `Mihomo >= v1.19.9`（主流版本均支持）。详情见 [references/clash-verge-local.md](./references/clash-verge-local.md)。
   - Clash 设 `find-process-mode: off`（无 `PROCESS-NAME` 规则时，macOS 上 `strict` 会让每个并发连接都扫内核进程表）、`fake-ip` 模式下**不挂冗余 `sniffer`**、**不加客户端 `tfo: true`**（防家庭/企业路由丢 SYN）。
   - 防 DNS 泄露铁律：`respect-rules: true` + `enhanced-mode: fake-ip` + `cache-algorithm: arc` + 国内 DoH（`223.5.5.5` / `1.12.12.12`）给 `proxy-server-nameserver` / `direct-nameserver` / `nameserver-policy(geosite:private,cn,apple-cn)` + 海外 DoH（`1.1.1.1` / `8.8.8.8`）给默认 `nameserver` + `GEOIP,CN,DIRECT,no-resolve`。
   - 拦截常见绕海超时埋点（`mmstat.com`、`browser.events.data.microsoft.com`），把用户所有自建 VPS IP 加入 `DIRECT` 规则防套娃回环。
   - **Shadowrocket 规则必须补齐 `DOMAIN-SET` 并本地镜像托管**：`blackmatrix7/ios_rule_script` 把 3,700+ 国内域名和 38,000+ 广告域名拆在 `*_Domain.list` 里，只挂 `China.list` 会漏掉 99% 国内 `.com` 域名！必须把 4 个文件全部拉到 VPS 本机 Nginx `:8443`（HTTP/2 + gzip + 每周 `systemd timer` 更新），彻底摆脱 jsDelivr 故障。

---

## 三、标准执行流程（拿到一台新 VPS 时按序推进）

### Step 1：建立免密 SSH、探测新 VPS 与确认需求
1. 从用户输入及本机 `~/.ssh/config` 梳理基础信息：**VPS IP、SSH 端口与用户、别名/节点名称、是否自有域名**，并自动汇集已有服务器的 `HostName` 用于直连防回环（切勿读取私钥内容）。
2. **优先打通 SSH 免密登录**（详见 [references/server-bootstrap-and-certs.md](./references/server-bootstrap-and-certs.md)）：
   - 先以 `BatchMode=yes` 非交互试探本机已有密钥能否免密登通；若已通，确认或补写 `~/.ssh/config` 别名后直接进入体检。
   - 若尚未配置免密（如用户仅提供了 IP 和端口让直接搭建）：先检查本机已有公钥（优先复用用户惯用的 VPS 密钥或默认密钥，无可用密钥时生成一把 ed25519 密钥），写入 `~/.ssh/config` 别名，再按实际公钥路径、端口、用户和 IP 给出可直接执行的 `ssh-copy-id` 命令请用户在本地终端完成一次密码授权（也灵活配合用户习惯，如提供公钥供控制台粘贴或采用用户主动提供的认证方式）；待非交互 `ssh <alias>` 验通后立刻推进部署。
3. SSH 只读体检新机：系统版本、CPU/内存、`ip -br addr`（确认网卡名、默认网关、有无公网 IPv6）、现有端口占用，并从 VPS 测试 Reality 伪装候选（`www.kernel.org` / `www.microsoft.com` / `www.nvidia.com` / `addons.mozilla.org`），挑选 **RTT < 2ms + TLS 1.3 + ALPN h2 + X25519MLKEM768** 的目标。
4. **先探端口**：从本机直连探测新 VPS 的高位 UDP（如 `25678`、`35678`）与 `2053/tcp` 确认机房上游未拦截，再决定是否启用端口跳跃与 `2053` 端口。

### Step 2：安装组件与签发证书
按 [references/server-bootstrap-and-certs.md](./references/server-bootstrap-and-certs.md) 完成：
- 安装最新版 `xray`（`/usr/local/bin/xray`）、`hysteria` v2（`/usr/local/bin/hysteria`）、`nginx`、`ufw`、`nftables`。
- 签发 Let's Encrypt 6 天短期 IP 证书（或域名证书）+ 配置每日两次 `certbot renew` timer 与 deploy-hook（reload Nginx + `try-restart` HY2）。
- 放行 UFW：`22/tcp`、`80/tcp`、`443/tcp`、`443/udp`、`2053/tcp`、`8443/tcp`、`20000:39999/udp`。

### Step 3：上传并运行单一事实源脚本
1. 将 [scripts/render_stack.py](./scripts/render_stack.py) 复制到新 VPS 的 `/root/<prefix>-install/render_stack.py` 并带参数运行（示例）：
   ```bash
   python3 /root/<prefix>-install/render_stack.py \
     --ip "<VPS_IP>" \
     --name "<显示名称，如 六六VPS>" \
     --prefix "<短前缀，如 66>" \
     --iface "<主网卡，如 eth0>" \
     --gateway "<默认网关IP>" \
     --sni "<实测最优SNI，如 www.kernel.org>" \
     --direct-ips "<逗号分隔的自有其他VPS IP，可选>"
   ```
   *(默认生成兼容 Mihomo `v1.19.9+` / Clash Verge `v2.4.7+` 的 Clash 订阅：`hop-interval: 240` + HY2/Vision 双节点；如所有 Clash 客户端均已升级 `Mihomo >= v1.19.22`，可追加 `--clash-include-xhttp` 开启 Clash 侧 XHTTP 兜底节点。)*
   脚本会幂等生成并部署全部配置（若已存在 `/etc/<prefix>vps/secrets.json` 则复用旧密钥与订阅路径，支持无痛升级不换订阅链接）：
   - `/etc/sysctl.d/99-zz-<prefix>vps.conf` + `/etc/systemd/journald.conf.d/<prefix>-limit.conf`
   - `/etc/<prefix>vps/{secrets.json,hy.yaml,xray.json,hy2-hop.nft,links}`
   - `/usr/local/sbin/<prefix>-net-tune.sh` + `<prefix>-net-tune.service`
   - `/usr/local/sbin/<prefix>-update-rules.sh` + `<prefix>-rules-update.{service,timer}`
   - `/etc/systemd/system/<prefix>-hy2.service` + `<prefix>-xray.service`
   - `/var/lib/<prefix>-sub/{clash,shadow,shadow.conf,rules-*.list}` + `/etc/nginx/sites-enabled/<prefix>-sub`
2. 启动并校验服务：
   - `/usr/local/bin/xray run -test -c /etc/<prefix>vps/xray.json`
   - `nginx -t && systemctl reload nginx`
   - `systemctl daemon-reload && systemctl enable --now <prefix>-net-tune.service <prefix>-hy2.service <prefix>-xray.service <prefix>-rules-update.timer`

### Step 4：端到端验收门禁（全部通过才算交付！）
**严禁修改正在运行的 Clash Verge 选中节点（会导致断流）**。按 [references/clash-verge-local.md](./references/clash-verge-local.md) 用本地 `/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo` 在临时端口（`17899`、关闭 TUN）做无损全链路验收：
1. **静态校验**：`verge-mihomo -t` 校验线上拉取的 Clash YAML（0 错误、0 警告）；Nginx `:8443` 全部 7 个订阅/规则端点返回 `HTTP/2 200`。
2. **三节点实测**：逐一测通 `HY2`、`VLESS Vision REALITY`、`VLESS REALITY XHTTP` 的延迟、出口 IP（确认为新 VPS IP）及 50 MB 单流下载速率。
3. **零丢包与跳端口核验**：
   - `tc -s qdisc show dev <iface>` 确认为 `fq limit 20000p flow_limit 4096p`，**无 `maxrate`**，`dropped 0`；
   - 压测前后 `nstat -az UdpRcvbufErrors UdpSndbufErrors` 增量为 **`0`**；
   - `nft list table ip vps<prefix>_hy2_hop` 命中计数器 `packets > 0`；
   - `mmstat.com` 本地毫秒级拦截，`www.baidu.com` 国内直连。
4. **本地 Clash Verge 与浏览器指导**：按 [references/clash-verge-local.md](./references/clash-verge-local.md) 检查用户本机 Clash Verge TUN/系统代理与全局 `Script.js`，并把 3 条订阅链接（Clash / Shadowrocket 节点 / Shadowrocket `.conf`）整理交付给用户。
