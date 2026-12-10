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
  <a href="pyproject.toml"><img alt="Zero Dependencies" src="https://img.shields.io/badge/dependencies-zero-10b981"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-64748b"></a>
</p>

---

## Why Gongyu

A single coding agent can write code, verify only its own assumptions, and declare success while real bugs slip through. Gongyu turns your existing coding CLIs into a disciplined, observable multi-agent team without touching your everyday chats:

- **Cross-family verification by default** — Separate **Tech Lead** orchestration from isolated **Writer** worktrees and an independent **Reviewer** from a different model family.
- **Observable, steerable workers** — Every worker runs in a persistent **Herdr GUI** (`herdr-app` + `hc`) terminal you can inspect or take over at any moment, with explicit human gates before commits, pushes, or live changes.
- **Zero intrusion, zero dependencies** — Installs only role-scoped definitions (`--agent tech-lead` / `codex -p tech-lead`), never edits your personal `AGENTS.md` or `CLAUDE.md`, and ships as one pure-Python 3.11+ wheel.

```mermaid
flowchart LR
    U["User"] --> TL["Tech Lead<br/>(--agent tech-lead)"]
    TL --> W["Writer<br/>(isolated git worktree)"]
    TL --> R["Cross-Family Reviewer<br/>(read-only, Herdr GUI)"]
    W -->|"test evidence + callback"| TL
    R -->|"verified findings + callback"| TL
    TL -->|"verify or rework"| G["Human Approval Gate<br/>(commit / push / release)"]
```

---

## Quick Start

Requires **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/) (or `pipx`). No git clone required:

```sh
# Install directly from GitHub (or install a release .whl from Releases)
uv tool install git+https://github.com/kangmingxuan/gongyu.git

# Inspect host readiness
gongyu doctor
```

Then hand setup to your favorite coding agent (`claude`, `agy`, `codex`, or `copilot`):

> Ask your coding agent to run `gongyu show docs/setup.md`, follow [the setup guide](docs/setup.md), and confirm the scope with you before applying changes.

Or run the flow yourself:

```sh
gongyu apply --dry-run      # Preview all managed files (zero writes)
gongyu apply                # Install core policy, skill, roles, and Herdr manuals
# Edit ~/.agents/local/tech-lead.md (see: gongyu show roles/local-tech-lead.md.template)
gongyu apply                # Re-render read-only role files with your local bindings
gongyu doctor --strict      # Confirm host convergence
```

---

## CLI Reference

| Command | Purpose |
| --- | --- |
| `gongyu doctor` | Read-only host, security, overlay, and convergence diagnostics (`--strict`, `--probe-versions`, `--json`). |
| `gongyu apply` | Two-phase (`preflight -> apply`) idempotent installation and role sync (`--dry-run`, `--check`, `--update-core`, `--runtime herdr\|none`). |
| `gongyu uninstall` | Ownership-verified removal of managed files and empty dirs while preserving `~/.agents/local/` and personal configs (`--dry-run`, `--json`). |
| `gongyu show [ASSET]` | List or print version-matched guides, role policies, skills, and Herdr templates bundled inside the wheel. |

---

## How the Files Fit Together

| Source | Installed purpose |
| --- | --- |
| [Tech Lead policy](roles/tech-lead.md) | `~/.agents/sources/tech-lead.md` supplies the shared orchestration rules. |
| [Local bindings starter](roles/local-tech-lead.md.template) | Owner-maintained `~/.agents/local/tech-lead.md` holding verified models, capabilities, and Primary Tech Lead. |
| [Dispatch checklist](skills/dispatch-brief/SKILL.md) | Installed skill (`gh skill preview kangmingxuan/gongyu dispatch-brief`) guiding every worker brief. |
| `gongyu apply` | Composes policy + local bindings into read-only role files (`0400` / `ReadOnly`) and persists logical scope in `~/.agents/gongyu.json`. |
| [Herdr assets](herdr/) | Optional starter configs for `herdr-core` templates and `herdr-app` launcher entries. |

Global instructions and local bindings always stay yours. Launch the Tech Lead explicitly; use ordinary sessions for workers; pass `--runtime none` for role files only.

---

## Guides

- [Setup guide](docs/setup.md) — Four-phase host convergence protocol for agents and humans.
- [Usage and smoke test](docs/usage.md) — Launch commands, 1-minute smoke test, and daily prompts.
- [Installation ownership](docs/overlays.md) — Managed vs. owner-owned file boundaries.
- [Permissions and safety](docs/permissions-and-safety.md) — Pre-launch permission gate and callback scopes.
- [Review and Shadow Trials](docs/methodology.md) — Cross-family review discipline and model evaluation.
- [Custom homes, launcher setup, and removal](docs/advanced.md) — Herdr templates, shell shortcuts, custom homes, and uninstall.
