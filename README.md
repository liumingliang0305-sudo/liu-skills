# liu-skills

Personal collection of battle-tested Agent Skills for coding, infrastructure, engineering documentation, and visual explanations.

## Available Skills

| Skill | Description |
| :--- | :--- |
| [`vps-proxy-setup`](./skills/vps-proxy-setup/SKILL.md) | End-to-end 3-node Linux VPS proxy setup & optimization (`Hysteria2` pure-BBR port hopping + `VLESS Vision REALITY` + `VLESS XHTTP REALITY`), zero-DNS-leak Clash Verge (Mihomo) & Shadowrocket subscriptions, local rule-set mirroring, Linux `fq`/`BBR` kernel tuning, and macOS Clash Verge local tuning. |
| [`canvas-explain`](./skills/canvas-explain/SKILL.md) | Generate zero-dependency, dual-mode (embedded + standalone browser) interactive HTML `<canvas>` illustrations with anti-overlap layout guarantees and light/dark theme adaptation. |
| [`notion-eng-notes`](./skills/notion-eng-notes/SKILL.md) | High-signal Notion engineering knowledge capture (stream vs. evergreen library separation, anti-commit-log constraints, ADR/Gotchas/Brag templates, full-width wide-table formatting). Sanitized template — fill in your own Notion page/database IDs or let the agent locate them via `notion-search`. |

## Install

Using the `skills` CLI:

```bash
npx skills add liumingliang0305-sudo/liu-skills
```

Or install a single skill:

```bash
npx skills add liumingliang0305-sudo/liu-skills --skill vps-proxy-setup
npx skills add liumingliang0305-sudo/liu-skills --skill canvas-explain
npx skills add liumingliang0305-sudo/liu-skills --skill notion-eng-notes
```
