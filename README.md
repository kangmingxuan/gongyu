<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/banner-light.svg">
    <img alt="Gongyu — Cross-Family Multi-Agent Orchestration" src=".github/assets/banner-dark.svg" width="100%">
  </picture>
</p>

<h1 align="center">Gongyu (攻玉)</h1>

<p align="center">
  <strong>Cross-family multi-agent orchestration for Claude Code, Codex CLI, GitHub Copilot CLI, and Antigravity (<code>agy</code>).</strong><br>
  <em>"他山之石，可以攻玉" — Stones from another hill can polish jade.</em>
</p>

<p align="center">
  <a href="https://github.com/kangmingxuan/gongyu/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/kangmingxuan/gongyu/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/kangmingxuan/gongyu/releases"><img alt="Release" src="https://img.shields.io/github/v/release/kangmingxuan/gongyu?color=10b981"></a>
  <a href="pyproject.toml"><img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776ab"></a>
  <a href="pyproject.toml"><img alt="Pure Python" src="https://img.shields.io/badge/pure--python-rich-10b981"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-64748b"></a>
</p>

---

## Why Gongyu

A single coding agent writes code, checks only its own assumptions, and declares victory while correlated blind spots slip into production. Gongyu turns your existing coding CLIs into an observable, evidence-routed engineering team without polluting your everyday chats:

| Dimension | Single Coding Agent | Gongyu Orchestration |
| --- | --- | --- |
| **Context & role** | Mixes planning, bulk file scans, edits, and self-review in one bloated context | Self-aware **Tech Lead** stays clean for specs and synthesis; workers execute bounded briefs |
| **Verification** | Same model grades its own work | Mandatory **cross-family reviewer** + falsification-first `git status` and test readback |
| **Capabilities & routing** | Fails or punts manual steps when one CLI lacks a browser or MCP | **Capability-first routing** across harnesses + SQLite-backed `Agent x Role` qualification (`ledger.db` -> `matrix.md`) |
| **Parallelism** | Ad-hoc background tasks or broken hybrid merges | Contract-first isolated `git worktree` checkouts, `Shadow Trials`, and **no Frankenstein code merges** |
| **Safety & control** | Blanket auto-approve or constant prompt fatigue | **Two-Tier Red Lines**, **One-Way Authority** prompt inspection in Herdr GUI, and untrusted-input taint gates |
| **Global footprint** | Edits global `AGENTS.md` / `CLAUDE.md` for every chat | Preserves global instructions. Pure-Python CLI with lazy-loaded Rich output and Windows NTFS junction support. |

```mermaid
flowchart LR
    U["User"] --> TL["Tech Lead<br/>(--agent tech-lead)"]
    M["local/matrix.md<br/>(<= 6,000 UTF-8 bytes from ledger.db)"] --> TL
    TL --> W["Writer<br/>(isolated git worktree)"]
    TL --> R["Cross-Family Reviewer<br/>(Herdr GUI + hc)"]
    W -->|"test evidence + hc send"| TL
    R -->|"verified findings + hc send"| TL
    TL -->|"gongyu ledger assess"| G["Human Approval Gate<br/>(push / PR / release)"]
```

---

## Quick Start

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/) (or `pipx`). Works on macOS, Linux, and Windows (no Windows Developer Mode required):

```sh
# Install directly from GitHub (or install a release .whl from Releases)
uv tool install git+https://github.com/kangmingxuan/gongyu.git

# Inspect host readiness
gongyu doctor
```

Hand one-shot onboarding to your favorite coding CLI (`claude`, `agy`, `codex`, or `copilot`):

> Ask your coding agent to run `gongyu show docs/setup.md`, follow [the setup guide](docs/setup.md), and confirm your harness scope and Primary Tech Lead before applying changes.

Or run the flow directly:

```sh
gongyu apply --dry-run      # Preview planned writes (no managed installation writes)
gongyu apply                # Install policy, skills, roles, local starter & ledger.db
# Fill verified models in ~/.agents/local/tech-lead.md
gongyu apply                # Compile read-only role files with your static bindings
gongyu doctor --strict      # Confirm convergence and print your Launch command
```

---

## CLI Reference

Use `-v` or `--verbose` with `doctor`, `apply`, `uninstall`, or `ledger open` for full records and paths. Each command that accepts `--json` also accepts `--color auto|always|never`. A nonempty `NO_COLOR` selects plain output. Redirect `show ASSET` to read the original file or `ledger matrix` to read the Markdown snapshot. An explicit `ledger matrix --color=always` selects the table in a pipe, with no ANSI escapes.

| Command | Purpose |
| --- | --- |
| `gongyu doctor` | Host, shadow, overlay, ledger, and static convergence diagnostics with no managed installation writes; prints copy-pasteable `Launch:` command (`--strict`, `--probe-versions`, `--json`). |
| `gongyu apply` | Two-phase (`preflight -> apply`) idempotent installation, trimmed overlay/ledger scaffolding, NTFS junction fallback, and role compilation (`--dry-run`, `--check`, `--update-core`, `--runtime herdr\|none`). |
| `gongyu ledger <subcommand>` | Dynamic `(harness, route, model, effort) x role` SQLite ledger and `<= 6,000 UTF-8 bytes` routing matrix (`assign`, `assess`, `decide`, `matrix`, `open`; `gongyu ledger <subcommand> --json`). |
| `gongyu uninstall` | Ownership-verified removal of managed roles, core assets, skill links/junctions, and scope-generated `hc`/`herdr-app` manuals while preserving `~/.agents/local/` and personal configs (`--dry-run`, `--json`). |
| `gongyu show [ASSET]` | List or print version-matched guides, role policies, skills, and Herdr templates bundled inside the wheel. |

---

## How the Files Fit Together

| Path / Asset | Purpose |
| --- | --- |
| [Tech Lead policy](roles/tech-lead.md) | Upstream orchestration rules installed to `~/.agents/sources/tech-lead.md`. |
| [Local bindings starter](roles/local-tech-lead.md.template) | Static owner bindings in `~/.agents/local/tech-lead.md` (capabilities, Primary Tech Lead, delegation override). |
| `local/ledger.db` & `local/matrix.md` | Warm SQLite ledger and Hot `<= 6,000 UTF-8 bytes` routing view managed via `gongyu ledger` (Cold artifacts live in `local/runs/`). |
| [Dispatch checklist](skills/dispatch-brief/SKILL.md) | Pre-dispatch and post-run verification skill (`dispatch-brief`) linked into active harnesses. |
| [Herdr assets](herdr/) | Optional starter configs for `herdr-core` worker templates and `herdr-app` GUI launcher entries. |

---

## Guides

- [Setup guide](docs/setup.md) — Code vs. prompt onboarding boundary, four-phase setup, and Windows junction support.
- [Usage and smoke test](docs/usage.md) — Launch commands, 1-minute workspace-read-only smoke test, capability routing prompts, and `gongyu ledger` loop.
- [Methodology](docs/methodology.md) — Two-layer architecture, `Agent x Role` state machine, parallel anti-patterns, `Shadow Trials`, and Cold/Warm/Hot memory.
- [Permissions and safety](docs/permissions-and-safety.md) — Platform-tiered containment, Two-Tier Red Lines, One-Way Authority, taint rules, and reference harness configs.
- [Installation ownership](docs/overlays.md) — Static vs. dynamic file ownership, read-only role targets, and safe uninstall.
- [Advanced setup and removal](docs/advanced.md) — Herdr GUI templates, shell shortcuts, custom homes, and cleanup.
