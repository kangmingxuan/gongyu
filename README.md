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

- **One source of truth (`~/.agents/`):** Share global instructions and skills across harnesses via safe symlinks, and generate read-only per-harness `tech-lead` configs from `~/.agents/sources/tech-lead.md` via `~/.agents/scripts/sync-tech-lead.py` (Python 3.11+) while keeping run artifacts and logs local (`~/.agents/local/`).
- **Cross-family verification by consequence:** Require at least one reviewer from a different model family than the last substantive editor whenever an edit affects command execution, effective permissions, data handling, or rules others rely on.
- **Evidence-based role assignment:** Start every machine at `n = 0` with semantic model placeholders and earn role promotions through logged real tasks and Shadow Trials.
- **Conservative by default:** Two-phase preflight installers (`--dry-run` / `-DryRun`), scoped `--harnesses` / `-Harnesses` selection, optional `--skip-herdr` / `-SkipHerdr`, zero hardcoded model IDs, and owner-confirmed permissions and delegation.

## Quick Start (Agent-Guided Onboarding)

Clone the repository and hand `START-HERE.md` to any AI coding agent you already use:

```bash
git clone https://github.com/kangmingxuan/gongyu.git
cd gongyu
```

Open your AI coding agent in the `gongyu` directory and paste:

```text
Read START-HERE.md and follow its Agent Onboarding Protocol.
First run Phase 1 (read-only environment probe).
Then present the 4 setup choices in Phase 2 and wait for my explicit confirmation before installing links, editing configs, or launching sessions.
```

Prefer running the installer manually? Preview changes with zero writes first:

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
├── START-HERE.md                      # Cross-platform Human & Agent interactive onboarding
├── LICENSE                            # MIT License
├── core/
│   ├── AGENTS.md                      # Portable global agent instructions (English)
│   ├── sources/tech-lead.md           # Single editable Tech Lead source (semantic placeholders, n=0)
│   ├── scripts/sync-tech-lead.py      # Cross-platform stdlib Python 3.11+ per-harness config generator
│   └── skills/
│       ├── dispatch-brief/SKILL.md    # 22-item dispatch brief checklist
│       └── maintain-local-ai-tools/   # Local AI CLI inventory & update skill
├── herdr/
│   ├── config.toml                    # restore_screen = true
│   ├── programs.json.template         # Herdr GUI Tech Lead launcher starter
│   └── templates/*.md.template        # Harness-level worker template skeletons
├── scripts/
│   ├── install.sh                     # macOS / Linux two-phase installer
│   └── install.ps1                    # Windows PowerShell 7 two-phase installer
├── docs/
│   ├── methodology.md                 # Harness-agnostic multi-agent principles
│   ├── permissions-and-safety.md      # 4 layers of safety, sandboxes, and delegation boundaries
│   └── overlays.md                    # Layering personal or team/enterprise overrides cleanly
└── tests/                             # Isolated installer tests and public-hygiene checks
```

## Documentation

- [START-HERE.md](START-HERE.md) — Step-by-step interactive onboarding protocol for humans and agents
- [docs/methodology.md](docs/methodology.md) — Multi-agent principles, consequence-based review gates, Role Matrix, and Shadow Trials
- [docs/permissions-and-safety.md](docs/permissions-and-safety.md) — Four layers of safety, sandbox callback opt-ins, and delegation rules
- [docs/overlays.md](docs/overlays.md) — How to layer personal preferences or private team/enterprise rules on top of Gongyu

## Companion Projects

Gongyu has **zero dependency** on any dotfiles or runtime manager. If you also want declarative OS, shell, font, and CLI runtime management across Windows, macOS, and Linux, see [oh-my-devenv](https://github.com/kangmingxuan/oh-my-devenv).
