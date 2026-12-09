# Gongyu (攻玉)

[![CI](https://github.com/kangmingxuan/gongyu/actions/workflows/ci.yml/badge.svg)](https://github.com/kangmingxuan/gongyu/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/kangmingxuan/gongyu)](https://github.com/kangmingxuan/gongyu/releases)

Pure cross-family multi-agent orchestration for **Claude Code**, **Codex CLI**, **GitHub Copilot CLI**, and **Antigravity CLI** (`agy`) running on **Herdr GUI** (`herdr-app` + `hc`) persistent, observable worker terminals.

*Inspired by the Chinese proverb "他山之石，可以攻玉" — stones from another hill can polish jade.*

## Why Gongyu

A single coding agent can edit a file, miss its own assumption, and declare success. Gongyu separates roles across harnesses and model families without touching your everyday chats:

```text
User -> Tech Lead (--agent tech-lead / codex -p tech-lead)
          ├──> Writer in isolated git worktree -> scoped change + real test evidence
          └──> Independent cross-family reviewer -> findings verified against primary sources
               Tech Lead reads both -> verify or rework -> human gate for external actions
```

- **Zero intrusion on your global configs:** Gongyu never modifies `~/.agents/AGENTS.md`, `~/.claude/CLAUDE.md`, `~/.gemini/AGENTS.md`, `~/.codex/AGENTS.md`, or `~/.copilot/copilot-instructions.md`. It installs role-scoped Tech Lead definitions (`--agent tech-lead` / `codex -p tech-lead`); note that Claude Code can still auto-discover custom agents in `~/.claude/agents/` by description.
- **Clean ownership separation (`~/.agents/`):** Upstream portable policy (`sources/tech-lead.md`, `scripts/{sync,audit}.py`, `skills/dispatch-brief/`) stays separate from machine-local bindings (`local/tech-lead.md`, `local/dispatch-log.md`, `local/runs/`). `sync.py` composes read-only per-harness Tech Lead configs deterministically.
- **Cross-family verification & Shadow Trials:** Requires a reviewer from a different model family than the last substantive editor whenever an edit affects command execution, effective permissions, data handling, or shared rules — plus built-in Shadow Trials to earn role assignments on real tasks.
- **Fast 2-question onboarding:** Hand [START-HERE.md](START-HERE.md) to any AI coding agent; read-only `audit.py --json` inspects the machine, asks only 2 questions on a fresh host, previews changes (`--dry-run` / `-DryRun`), and verifies convergence with `audit.py --strict`.

## Quick Start (Agent-Native Onboarding)

Clone the repository and hand `START-HERE.md` to any AI coding agent you already use:

```bash
git clone https://github.com/kangmingxuan/gongyu.git
cd gongyu
```

Open your AI coding agent in `gongyu` and paste:

```text
Read START-HERE.md and follow its Agent Convergence Protocol.
Run Phase 1 (read-only audit via core/scripts/audit.py --json) first, summarize the state, and wait for my approval before installing or changing any files.
```

Prefer running manually? Install **Herdr GUI** (`herdr-app` + `hc`) first, then preview with zero disk writes:

- **Read-only audit:** `python3 core/scripts/audit.py --json` (macOS/Linux) or `python core\scripts\audit.py --json` (Windows)
- **macOS / Linux:** `bash ./scripts/install.sh --harnesses claude,codex --dry-run`
- **Windows (PowerShell 7):** `& .\scripts\install.ps1 -Harnesses copilot,codex -DryRun`

Add `--skip-herdr` / `-SkipHerdr` only for role-files-only or headless CI runs. Once `audit.py --strict` reports `state: converged` with `selection.herdr_route == "herdr-gui"`, follow **[docs/first-run.md](docs/first-run.md)** for the 1-minute smoke test and your first real task.

## Supported Harnesses & Runtime

| Component | Tech Lead | Worker Dispatch | What Gongyu Manages |
| --- | --- | --- | --- |
| `claude` | `--agent tech-lead` | Yes | Read-only `~/.claude/agents/tech-lead.md` + orchestration skill links in `~/.claude/skills/` |
| `agy` | `--agent tech-lead` | Yes | Read-only `~/.gemini/config/agents/tech-lead.md` (explicit 9-tool allowlist) + skill links in `~/.gemini/config/skills/` |
| `copilot` | `--agent tech-lead --model <model>` | Yes | Read-only `<effective Copilot home>/agents/tech-lead.agent.md` (`disable-model-invocation: true`, zero symlinks needed) |
| `codex` | `--no-daemon -p tech-lead` | Yes | Read-only `<effective Codex home>/tech-lead.config.toml` (Profile V2, zero symlinks needed) |
| **Herdr GUI** (`herdr-app` + `hc`) | Required for dispatch | Required | Persistent addressable worker terminals (`hc run --bg`), screen inspection (`hc read`), human takeover (`hc attach`), and worktree coordination |

## Repository Layout

```text
gongyu/
├── README.md                           # Project overview and quick start
├── START-HERE.md                       # Lean 2-question agent convergence protocol
├── LICENSE                             # MIT License
├── core/
│   ├── sources/tech-lead.md            # Upstream portable Tech Lead policy
│   ├── templates/local-tech-lead.md.template  # Starter ~/.agents/local/tech-lead.md (n=0)
│   ├── scripts/
│   │   ├── sync.py                     # Stdlib Python 3.11+ role composer & generator
│   │   └── audit.py                    # Read-only host convergence auditor (--json / --strict)
│   └── skills/dispatch-brief/SKILL.md  # Concise dispatch brief checklist
├── herdr/                              # Optional Herdr GUI config, programs.json & templates
├── scripts/
│   ├── install.sh                      # macOS / Linux two-phase preflight -> apply installer
│   └── install.ps1                     # Windows PowerShell 7 two-phase installer
├── tests/                              # Hygiene, sync/audit unit, Bash & PowerShell test suites
└── docs/
    ├── first-run.md                    # 1-minute smoke test & first real task inside Herdr GUI
    ├── methodology.md                  # Multi-agent orchestration methodology
    ├── overlays.md                     # Ownership layers & coexistence with personal dotfiles
    ├── permissions-and-safety.md       # Safety layers, callback grants & safe delegation default
    ├── migration.md                    # Upgrading from v0.1.0, v0.2.0, or v0.3.x
    └── advanced.md                     # Optional Herdr GUI templates, shortcuts, custom homes & cleanup
```

## Documentation

- [START-HERE.md](START-HERE.md) — Lean 4-phase convergence protocol (fresh install and routine updates)
- [docs/first-run.md](docs/first-run.md) — Exact launch commands, 1-minute smoke test, and Day-1 prompts inside Herdr GUI
- [docs/methodology.md](docs/methodology.md) — Why separate roles, cross-family review, and Shadow Trials
- [docs/overlays.md](docs/overlays.md) — Directory ownership boundaries and coexistence with personal dotfiles
- [docs/permissions-and-safety.md](docs/permissions-and-safety.md) — Safety boundaries, callback scopes, and default safe delegation
- [docs/migration.md](docs/migration.md) — Migrating from `v0.1.0`, `v0.2.0`, or `v0.3.x`
- [docs/advanced.md](docs/advanced.md) — Optional Herdr GUI templates, shell shortcuts, custom homes, live drills, and manual cleanup

## Companion Project

Gongyu has **zero dependency** on any dotfiles or runtime manager, and never touches your global `AGENTS.md`. If you also want declarative OS, shell, global `AGENTS.md`, and CLI runtime management across Windows, macOS, and Linux, see [oh-my-devenv](https://github.com/kangmingxuan/oh-my-devenv).
