---
name: canvas-explain
description: "使用 canvas 插画配合少许纯文字讲解来解释上述内容。通过 /canvas-explain 命令调用，或当用户要求用 canvas 插画图解上文内容时使用。"
---

使用 `<canvas>` 交互插画配合少许纯文字讲解来解释上文内容：在 artifact 目录创建自包含 `.html` 文件（`UserFacing: true`, `RequestFeedback: false`）并通过 `<agent-embed>` 展示，同时确保该 HTML **脱离聊天宿主后在任意普通浏览器、离线环境或第三方 iframe 中也能完整美观地渲染**。

> **外壳模板**：生成 HTML 前先参考 [portable-shell.html](references/portable-shell.html)，直接复用其零依赖样式、双栖宿主检测与主题同步机制。

## 跨环境便携与双栖渲染约束（必须遵守）

1. **零外部依赖，纯内联 CSS**：
   - **禁止**引入 `https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js` 或任何外部 CDN 脚本/字体/样式。
   - 所有控件、排版、按钮、分隔线与按钮 reset（`appearance: none`、明确中文字体栈、`box-sizing: border-box`）全部用 `<style>` 原生内联 CSS 实现，保证离线与无代理环境秒开且排版一致。
2. **绝不覆盖宿主 `:root` 变量，同时自带完整明暗回退**：
   - **禁止**在 `:root` 直接声明 `--background`、`--foreground`、`--card`、`--card-border`、`--primary` 等宿主变量名（避免与内嵌宿主注入样式冲突）。
   - 改为在 `:root` 声明私有回退变量 `--ce-fb-*`（配合 `@media (prefers-color-scheme: light)` 与 `:root[data-ce-theme="light"|"dark"]`），在 `body` 上用 `var(--foreground, var(--ce-fb-fg))`、`var(--card-border, var(--border, var(--ce-fb-border)))` 形式逐项解析。
   - **禁止**在 JS 内联样式里写裸 `var(--card-border)` / `var(--muted-foreground)`，必须使用已解析的 `pal.*` 颜色值或带回退的 `--ce-*` 变量；半透明色用 1×1 探针 canvas 转 `rgba(...)`（`withAlpha`），避免 `color-mix` 在旧 WebView 失效。
3. **自动区分内嵌态与独立浏览器态（`data-ce-host`）**：
   - 启动时及监听 `themechange` / `MutationObserver(html, head)` / `prefers-color-scheme` 变化时，检测宿主是否注入了 `--foreground` 或 `--background`：
     - **内嵌态 (`data-ce-host="embedded"`)**：`body` 保持透明背景、无外框与阴影、贴合聊天列宽（禁止 `100vh` / `height: 100%`），隐藏独立主题切换按钮，完全跟随宿主主题。
     - **独立态 (`data-ce-host="standalone"`)**：`body` 填充对应明暗底色（`var(--ce-fb-page)`，彻底杜绝白底配深色画布的“阴阳屏”），内容包在居中限宽卡片容器（`max-width: 1020px; margin: 0 auto`）内，避免大屏下画布无限拉伸或文字贴边裁切，并在顶栏显示轻量的明/暗主题切换按钮。
4. **Canvas 主题与页面背景严格一致**：
   - `isLightTheme()` 在独立态只看手动切换 `data-ce-theme` 与 `prefers-color-scheme`；在内嵌态按 `html.light`/`html.dark` → 探针 canvas 解析 `--background` 亮度（兼容 hex/rgb/hsl/oklch）→ `prefers-color-scheme` 顺序判断。
   - 线条标签胶囊背景（`pillBg`）必须为不透明颜色并与当前画布底色匹配。

## 布局与防遮挡硬约束

1. **独立走线通道，禁止连线穿卡片**：
   - 节点按清晰网格排布，预留独立空白通道（顶部/底部绕行通道 `≥ 32px`、行间通道 `≥ 40px`、列间通道 `≥ 64px`）。
   - 跨非相邻节点的连线必须沿空白通道走圆角正交折线（显式 waypoints），严禁直线或大弧度贝塞尔曲线横穿中间节点。
   - 多节点分别连向另一侧目标（如工具/组件映射图）时，源列表优先使用**单列纵向排布**，避免双列时左列连线横穿右列卡片；两侧保留足够宽的空白连线通道（`≥ 90px`）。
2. **标签严格留在通道内，长说明下沉底部**：
   - 连线上的胶囊标签必须落在空白通道内，估算宽度须小于所在通道可用宽度；窄缝仅放 2–6 字短标签，详细说明统一放到底部解说条，不把长句子塞在节点间隙里。
   - 同一步骤内的多条连线标签须错开位置，避免彼此贴边或重叠；卡片内标题、副标题与角标须留足内边距，严禁文字溢出或左右挤压。
3. **交付前必须做几何碰撞自检**：
   - 写完或改完 HTML 后，用简短 Python 脚本按保守字宽（+12% 余量、2px 外边距）检查所有逻辑坐标：
     - 任意标签包围盒不与任何节点矩形相交；
     - 任意连线线段不穿越无关节点；
     - 同一步骤内任意两个标签互不相交且不越界；
     - 卡片内文字宽度不超过容器可用宽度。
   - 若检出任何碰撞或紧贴，必须修正坐标/精简文案并复检至 `0 issues` 后再输出。

## 动画节奏与展示体验

- **舒缓可读**：包含动画时，数据流动节奏不要太快（单步停留约 5 秒、脉冲缓入缓出、同步骤多条因果连线错峰流动），便于看清先后次序与流转细节。
- **可控交互**：多步骤图提供场景切换、暂停/播放、上一步/下一步及底部动态解说栏；点击节点或胶囊可跳转/锁定查看详情。
- **紧凑高清与响应适配**：单张内嵌画布总高尽量控制在 450px 以内（复杂主题拆成 2 张聚焦画布，避免聊天框滚动裁切）；使用 `devicePixelRatio` 缩放、`ResizeObserver` 自适应，窄屏下为画布保留最小可读宽度并允许横向滚动（`overflow-x: auto`），避免文字缩成微粒。
