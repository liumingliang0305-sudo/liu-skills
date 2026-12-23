# macOS Clash Verge Rev 与浏览器本地最优配置指南

本参考记录经本机实测验证的 **Clash Verge Rev（Mihomo 内核）本地配置**、**无损隔离验证法** 与 **YouTube 4K 极致提速要点**。

## 1. Clash Verge Rev 本地关键路径（macOS）

- 配置目录：`~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/`
  - `verge.yaml`：GUI 开关（TUN 模式、系统代理、混合端口 `7897`、`auto_close_connection` 等）
  - `config.yaml`：Clash Verge 托管的内核基础配置（`tun` 参数、`mixed-port`、`unified-delay` 等）
  - `profiles.yaml`：订阅索引与各策略组当前选中项
  - `profiles/Script.js`：全局扩展脚本（作用于全部订阅）
  - `clash-verge.yaml`：最终合并后生效的运行时配置（只读检查，勿直接手改）
  - `logs/latest.log`：订阅更新与内核配置校验日志
- 隔离校验可用内核二进制：`/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo`
- 运行中服务只读 Socket：`/var/run/clash-verge-service/users/$(id -u)/verge-mihomo.sock`

---

## 2. 本机 Clash Verge 最优设置（实测 +51% 浏览器带宽）

### A. 为什么浏览器走系统代理或 TUN MTU 9000 快 51%？
同节点实测下载 Google CDN 50 MB：
- 仅开 TUN（默认 `mtu: 1500`、`stack: mixed`）：`68.3 Mbps`，TLS 握手 `348 ms`
- 走 Clash HTTP 代理（`127.0.0.1:7897`）：**`102.9 Mbps`（+51%）**，TLS 握手 **`178 ms`（快一倍）**

**推荐配置（二选一或叠加）：**
1. **TUN 模式 + 系统代理同时开启（最稳最快）**：
   - Chrome / 浏览器自动走 `127.0.0.1:7897` 吃满 100+ Mbps，终端 / Docker / 桌面 App 继续无缝走 TUN。
2. **若只开 TUN 模式**：
   - 在 Clash Verge → 设置 → TUN 模式设置中，将 **MTU 从 `1500` 改为 `9000`**（大幅降低 macOS `utun` 内核态/用户态拷包开销），`route-exclude-address` 保留内网段 `10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`。

### B. 策略组选法与防误操作
- 导入新订阅后，务必在 **代理** 页将主选择组选到 **`故障转移`**（不要手动锁死在单节点 `HY2`，否则 30s 自动切 `VLESS Vision REALITY` 不会生效）。
- 关闭 Clash Verge 内置 DNS 覆写（`enable_dns_settings: false`），让订阅内自带的防泄露 `dns` 生效，避免被默认模板里的 `8.8.8.8` 明文 DNS 覆盖。

### C. 全局扩展脚本 `profiles/Script.js` 规范
如果用户启用了全局 `Script.js` 兜底国内分流，必须确保：
- 仅向 `rules` 的 `MATCH/FINAL` 之前按去重插入国内直连规则（`DOMAIN-SUFFIX,modelscope.cn,DIRECT`、`GEOSITE,CN,DIRECT`、`GEOIP,CN,DIRECT,no-resolve`）；
- **严禁覆盖**订阅自带的海外默认 `dns.nameserver`（仅当 `dns.nameserver` 为空时才兜底），避免破坏防 DNS 泄露；
- `default-nameserver` 用纯 IP（`223.5.5.5`、`119.29.29.29`），`proxy-server-nameserver` / `direct-nameserver` / `nameserver-policy["geosite:cn,private"]` 用国内 IP-DoH（`https://223.5.5.5/dns-query`、`https://1.12.12.12/dns-query`）。

### D. Chrome 彻底消除 4K YouTube 首次 QUIC 探测延迟（可选）
- 订阅已内置 `AND,((NETWORK,UDP),(DST-PORT,443)),REJECT` 将 YouTube 强制走 HY2 可靠 TCP 流（实测 4K 带宽从 `5 Mbps` 暴涨至 `120 Mbps`）。
- macOS TUN 模式下 UDP `REJECT` 不回 ICMP，Chrome 首次访问新域名仍会做约 300ms 的 QUIC 竞速；在 Chrome 地址栏打开 `chrome://flags/#enable-quic` → 设为 **`Disabled`** 并重启浏览器，即可彻底消除这 300ms 探测延迟。

### E. Clash Verge / Mihomo 内核版本兼容规范（多人共享订阅必看）

不同设备上 Clash Verge 内置的 Mihomo 内核版本可能不一致（例如 Clash Verge `v2.4.7` 默认内置 `v1.19.21`，而新版已到 `v1.19.33+`）。若使用了高版本专属语法，旧客户端会在导入或切换订阅时直接报校验失败并回滚：

| 配置项 | 最低 Mihomo 版本 | 典型报错 | 推荐兼容策略 |
| :--- | :--- | :--- | :--- |
| `hop-interval: "180-300"`（区间字符串） | `v1.19.22+` | `proxy 0: cannot parse 'hop-interval' as int: strconv.ParseInt: parsing "180-300": invalid syntax` | **统一改写为整数 `hop-interval: 240`**，所有版本通用且保持 4 分钟低抖动跳端口频率 |
| `network: xhttp` + `xhttp-opts` | `v1.19.22+` | 节点解析失败 / 不支持 `xhttp` 传输层 | **通用 Clash 订阅默认省略 XHTTP 节点**，仅保留 `HY2` + `VLESS Vision REALITY` 双节点（服务端 `2053/tcp` 与 Shadowrocket 三节点不变）；确认全员 `>= v1.19.22` 时再加 `--clash-include-xhttp` |
| `reality-opts.support-x25519mlkem768: true` | `v1.19.9+` | 旧版 Mihomo 忽略或报错 | 主流版本均已支持；仅极老内核需要移除该行 |

**排查与升级指引**：
- 在客户端打开「**设置 → Clash 设置 → Clash 内核**」确认当前版本号；
- 如需使用完整三节点或区间 `hop-interval`，点击「Clash 内核」旁齿轮更新内核（或更新 Clash Verge 客户端）至 `v1.19.22+` 即可；
- 如不方便要求其他使用者升级，直接运行 `render_stack.py`（默认即兼容模式：`hop-interval: 240` + HY2/Vision 双节点），保留原订阅链接原地更新即可。

---

## 3. 无损隔离验证命令（绝不打断用户当前代理！）

Clash Verge 默认 `auto_close_connection: true`，**绝对不要通过 unix socket 切换用户正在用的代理组去测速**。改为用自带的 `verge-mihomo` 在临时端口起一个无 TUN 隔离进程验收全部三个节点：

```bash
SUB_URL="https://<VPS_IP>:8443/<clash_token>.yaml"
TMPDIR="/tmp/verify-mihomo-$$"
CLASH_DIR="$HOME/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev"
MIHOMO="/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo"

mkdir -p "$TMPDIR"
curl -fsS --http2 "$SUB_URL" -o "$TMPDIR/sub.yaml"
ln -sf "$CLASH_DIR/Country.mmdb" "$TMPDIR/Country.mmdb"
ln -sf "$CLASH_DIR/geosite.dat"  "$TMPDIR/geosite.dat"
ln -sf "$CLASH_DIR/geoip.dat"    "$TMPDIR/geoip.dat"

# 1. 静态语法与 GeoData 校验（必须 0 警告通过）
"$MIHOMO" -t -d "$TMPDIR" -f "$TMPDIR/sub.yaml"

# 2. 起隔离实例（17899 代理端口 + 19099 控制端口，无 TUN）
printf "mixed-port: 17899\nexternal-controller: 127.0.0.1:19099\n" | cat - "$TMPDIR/sub.yaml" > "$TMPDIR/test.yaml"
"$MIHOMO" -d "$TMPDIR" -f "$TMPDIR/test.yaml" > "$TMPDIR/mihomo.log" 2>&1 &
MPID=$!
trap 'kill $MPID 2>/dev/null || true; rm -rf "$TMPDIR"' EXIT
sleep 2

# 3. 逐节点测延迟、出口 IP、50MB Google CDN 单流速率
# 用 curl -X PUT http://127.0.0.1:19099/proxies/<group> 切换隔离实例节点，
# 再用 curl -x http://127.0.0.1:17899 测 https://api.ipify.org 与 dl.google.com 50MB
```
