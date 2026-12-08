# Gongyu (攻玉)

Cross-family multi-agent orchestration for **Claude Code**, **Codex CLI**, **GitHub Copilot CLI**, and **Antigravity CLI** (`agy`), with optional persistent terminal delegation via **Herdr** (`hc` / `herdr-app`).

*Inspired by the Chinese proverb "他山之石，可以攻玉" — stones from another hill can polish jade.*

## Why Gongyu

A single coding agent can edit a file, miss its own assumption, and declare success. Gongyu separates roles across harnesses and model families:

```text
User -> Tech Lead (--agent tech-lead / codex -p tech-lead)
          ├──> Writer in isolated git worktree -> scoped change + real test evidence
          └──> Independent cross-family reviewer -> findings verified against primary sources
               Tech Lead reads both -> verify or rework -> human gate for external actions
```

- **Layered single source of truth (`~/.agents/`):** Keep upstream portable rules (`sources/`, `scripts/`, `skills/`) separate from owner overlays and machine-local state (`local/`), compose read-only `~/.agents/AGENTS.md` and per-harness `tech-lead` configs with `~/.agents/scripts/sync.py` (Python 3.11+), and inspect host convergence with read-only `~/.agents/scripts/audit.py --json`.
- **Cross-family verification by consequence:** Require at least one reviewer from a different model family than the last substantive editor whenever an edit affects command execution, effective permissions, data handling, or rules others rely on.
- **Evidence-based role assignment:** Start every machine at `n = 0` from starter templates (`core/templates/local-*.md.template`) and earn role promotions through logged real tasks and Shadow Trials.
- **Agent-native convergence:** One idempotent protocol (`START-HERE.md`) handles fresh machines, routine upstream updates, and migrations from older layouts — backed by read-only `audit.py --json`, two-phase preflight installers (`--dry-run` / `-DryRun`), scoped `--harnesses` / `-Harnesses` selection, optional `--skip-herdr` / `-SkipHerdr`, zero hardcoded model IDs, owner-confirmed harness permission modes, and safe in-scope worker delegation by default (with per-machine opt-out).

## Quick Start (Agent-Native Onboarding & Convergence)

Clone or update the repository and hand `START-HERE.md` to any AI coding agent you already use:

```bash
git clone https://github.com/kangmingxuan/gongyu.git
cd gongyu
```

Open your AI coding agent in the `gongyu` directory and paste:

```text
Read START-HERE.md and follow its Agent Convergence Protocol.
First run Phase 1 (read-only audit via core/scripts/audit.py --json).
Summarize the current host state and present only the required choices or proposed actions, then wait for my explicit confirmation before installing, editing configs, or launching sessions.
```

Prefer running the audit and installer manually? Preview changes with zero writes first:

- **Read-only audit:** `python3 core/scripts/audit.py --json` (macOS/Linux) or `python core\scripts\audit.py --json` (Windows)
- **macOS / Linux:** `bash ./scripts/install.sh --harnesses claude,codex --dry-run`
- **Windows (PowerShell 7):** `& .\scripts\install.ps1 -Harnesses copilot,codex -DryRun`

Add `--skip-herdr` (Bash) or `-SkipHerdr` (PowerShell) if you do not use Herdr.

## Supported Harnesses

| Harness | Tech Lead | Worker Dispatch | Notes |
| --- | --- | --- | --- |
| `claude` | Yes (`--agent tech-lead`) | Yes | Generates read-only `~/.claude/agents/tech-lead.md` (omits `tools` to inherit all tools), links skills, and adds `@~/.agents/AGENTS.md` import in `~/.claude/CLAUDE.md` |
| `agy` | Yes (`--agent tech-lead`) | Yes | Generates read-only `~/.gemini/config/agents/tech-lead.md` (`mainAgent: true`, `subagent: false`, explicit 9-tool allowlist excluding built-in subagent/swarm tools while keeping global MCPs), links `~/.gemini/AGENTS.md` and skills |
| `copilot` | Yes (`--agent tech-lead`) | Yes | Generates read-only `<effective Copilot home>/agents/tech-lead.agent.md` (`disable-model-invocation: true`, omits `tools` to inherit all tools) and links `<effective Copilot home>/copilot-instructions.md` |
| `codex` | Yes (`-p tech-lead`) | Yes | Generates read-only `<effective Codex home>/tech-lead.config.toml` (Profile V2 setting only `developer_instructions`) and links `<effective Codex home>/AGENTS.md` |
| `herdr` (`hc` / `herdr-app`) | Optional | Optional | Persistent addressable worker terminals, screen inspection, and worktree coordination |

## Repository Layout

```text
gongyu/
├── README.md                          # Project overview and quick start
├── START-HERE.md                      # Unified Human & Agent convergence protocol (fresh, update, migrate)
├── LICENSE                            # MIT License
├── core/
│   ├── sources/
│   │   ├── global.md                  # Upstream portable global agent instructions
│   │   └── tech-lead.md               # Upstream portable Tech Lead policy (zero model placeholders)
│   ├── templates/
│   │   ├── local-global.md.template   # Starter template for ~/.agents/local/global.md
│   │   └── local-tech-lead.md.template# Starter template for ~/.agents/local/tech-lead.md (n=0)
│   ├── scripts/
│   │   ├── sync.py                    # Cross-platform stdlib Python 3.11+ composer & generator
│   │   └── audit.py                   # Read-only host convergence audit (--json / --strict)
│   └── skills/
│       ├── dispatch-brief/SKILL.md    # 22-item dispatch brief checklist
│       └── maintain-local-ai-tools/   # Local AI CLI inventory & update skill
├── herdr/
│   ├── config.toml                    # restore_screen = true
│   ├── programs.json.template         # Herdr GUI Tech Lead launcher starter
│   └── templates/*.md.template        # Harness-level worker template skeletons
├── scripts/
│   ├── install.sh                     # macOS / Linux two-phase installer (Bash 3.2+)
│   └── install.ps1                    # Windows PowerShell 7 two-phase installer
├── docs/
│   ├── methodology.md                 # Harness-agnostic multi-agent principles
│   ├── permissions-and-safety.md      # 4 layers of safety, sandboxes, and delegation boundaries
│   └── overlays.md                    # Ownership layers, composition rules, and personal/team overlays
└── tests/                             # Sync, audit, isolated installer, and public-hygiene tests
```

## Documentation

- [START-HERE.md](START-HERE.md) — Unified interactive convergence protocol for fresh machines, upstream updates, and migrations
- [docs/methodology.md](docs/methodology.md) — Multi-agent principles, consequence-based review gates, Role Matrix, and Shadow Trials
- [docs/permissions-and-safety.md](docs/permissions-and-safety.md) — Four layers of safety, sandbox callback opt-ins, and delegation rules
- [docs/overlays.md](docs/overlays.md) — Directory ownership contract and how to layer personal or private team overlays cleanly

## Companion Projects

Gongyu has **zero dependency** on any dotfiles or runtime manager. If you also want declarative OS, shell, font, and CLI runtime management across Windows, macOS, and Linux, see [oh-my-devenv](https://github.com/kangmingxuan/oh-my-devenv).
