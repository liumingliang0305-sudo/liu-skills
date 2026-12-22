# liu-skills

Personal collection of battle-tested Agent Skills for coding, infrastructure, and visual explanations.

## Available Skills

| Skill | Description |
| :--- | :--- |
| [`vps-proxy-setup`](./skills/vps-proxy-setup/SKILL.md) | End-to-end 3-node Linux VPS proxy setup & optimization (`Hysteria2` pure-BBR port hopping + `VLESS Vision REALITY` + `VLESS XHTTP REALITY`), zero-DNS-leak Clash Verge (Mihomo) & Shadowrocket subscriptions, local rule-set mirroring, Linux `fq`/`BBR` kernel tuning, and macOS Clash Verge local tuning. |
| [`canvas-explain`](./skills/canvas-explain/SKILL.md) | Generate zero-dependency, dual-mode (embedded + standalone browser) interactive HTML `<canvas>` illustrations with anti-overlap layout guarantees and light/dark theme adaptation. |

## Install

Using the `skills` CLI:

```bash
npx skills add liumingliang0305-sudo/liu-skills
```

Or install a single skill:

```bash
npx skills add liumingliang0305-sudo/liu-skills --skill vps-proxy-setup
npx skills add liumingliang0305-sudo/liu-skills --skill canvas-explain
```
