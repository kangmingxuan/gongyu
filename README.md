<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset=".github/assets/banner-light.svg">
    <img alt="Gongyu — Cross-Family Multi-Agent Orchestration" src=".github/assets/banner-dark.svg" width="100%">
  </picture>
</p>

<h1 align="center">Gongyu (攻玉)</h1>

<p align="center">
  <strong>Cross-family multi-agent orchestration for Claude Code, Codex CLI, GitHub Copilot CLI, Antigravity (<code>agy</code>), and Kimi workers.</strong><br>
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

Gongyu installs a Tech Lead role, the `dispatch-brief` and `harness-probe` skills, and local routing records. It supports Claude Code, Codex CLI, GitHub Copilot CLI, Antigravity, and Kimi (worker only). It installs roles for selected lead-capable harnesses. It does not change your global instruction files.

You launch the Tech Lead in one of those tools. The Tech Lead plans the work and hands scoped tasks to workers. For changes that meet the review criteria, a reviewer from a different model family than the last substantive editor checks the result. You approve deliveries such as merges, releases, and changes to live systems. Task-branch pushes and PRs in your own repositories are in-scope work.

Worker dispatch through Herdr is optional. `--runtime none` installs the Tech Lead role without worker dispatch. With Herdr, the Tech Lead checks `hc --skill` and `herdr-app --skill` on demand under Gongyu's safety rules.

With `--runtime herdr`, `gongyu apply` generates a launcher for each registered Tech Lead and a template for each worker registered with `gongyu config worker`. `gongyu doctor --strict` verifies these assets before launch. [Herdr setup](docs/advanced.md#1-herdr-gui-integration-herdr-app--hc)

**Upgrading from 0.13?** Follow the [prose overlay and lead migration](docs/usage.md#upgrade-from-013).

**Upgrading from v0.11.0?** Review the [installation record migration](docs/setup.md#upgrade-from-v0110) before running `gongyu apply`. Older releases cannot read the new record.

Example: preview a Codex-only install without worker dispatch, then confirm it is ready. `example` stands in for a real model ID.

```text
$ gongyu apply --dry-run --harnesses codex --runtime none
╭─ gongyu apply --dry-run (no files written) ──────────────────────────────────╮
│ Harnesses  codex (explicit)                                                  │
│ Runtime    none (no worker dispatch)                                         │
│                                                                              │
│  Action     Kind        Path                                                 │
│  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━           │
│  [create]   core        ~/.agents/sources/tech-lead.md                       │
│  [create]   core        ~/.agents/skills/dispatch-brief/SKILL.md             │
│  [create]   core        ~/.agents/skills/harness-probe/SKILL.md              │
│  [create]   directory   ~/.agents/local/runs                                 │
│  [create]   overlay     ~/.agents/local/tech-lead.md                         │
│  [create]   ledger      ~/.agents/local/ledger.db                            │
│  [create]   matrix      ~/.agents/local/matrix.md                            │
│  [create]   role        ~/.codex/tech-lead.config.toml                       │
│  [create]   scope       ~/.agents/gongyu.json                                │
│                                                                              │
╰──────────────────────────────────────────────────────────────────────────────╯
Plan: 9 to create, 0 to update, 0 conflicts.
Next: gongyu apply --harnesses codex --runtime none
```

After the owner approves the plan, run the exact `Next:` command. Register each verified Tech Lead with `gongyu config lead add`. Each harness can have one lead. The owner chooses which lead to start. There is no default. Edit the prose overlay, then run the same apply command again. See the [setup guide](docs/setup.md#installation-checklist). Then confirm the result:

```text
$ gongyu doctor --strict
╭─ gongyu doctor v0.24.2 ──────────────────────────────────────────────────────╮
│ Status: Ready (converged)                                                    │
│ Harnesses          codex (saved)                                             │
│ Runtime            none (no worker dispatch)                                 │
│ Local config       ok  ~/.agents/local/tech-lead.md                          │
│ Tech Lead          codex / default / example / high                          │
│ Routing history    valid  ~/.agents/local/ledger.db | 0 unassessed, 0 active │
│                    grants/cooldowns                                          │
│ CLIs               1/1 selected ready (codex)                                │
│ Files              6 up to date, 0 pending                                   │
╰──────────────────────────────────────────────────────────────────────────────╯
Launch: codex --no-daemon -p tech-lead -m "example" -c model_reasoning_effort="high"
Next: Verify permissions and follow the role-load check in gongyu show docs/usage.md.
```

## Why Gongyu

A single coding agent checks only its own assumptions, so its blind spots can reach production. Gongyu turns the coding tools you already use into a team that checks each other.

| Need | Outcome |
| --- | --- |
| Keep work focused | The Tech Lead plans and reviews results while workers execute scoped briefs. |
| Review changes | For changes that meet the [review criteria](docs/methodology.md#2-capability-first--evidence-based-routing), a reviewer from a different model family than the last substantive editor checks the work. On a single-family host, the Tech Lead records the review as pending and stops for explicit owner authorization. The Tech Lead verifies Git status and test output. |
| Route work | The Tech Lead selects tools by capability and uses local qualification records for routing. |
| Run work in parallel | Parallel writers use separate Git worktrees and agree on shared interfaces before they start. [Controlled trials and merge rules](docs/methodology.md#4-parallel--redundant-execution-rules) describe how to compare their work. |
| Control risky actions | [Safety rules](docs/permissions-and-safety.md) define approval, prompt inspection, and handling of untrusted input. |
| Keep personal instructions | Gongyu preserves global instructions. The CLI is pure Python and loads Rich lazily for styled human output. On Windows, it can use [NTFS directory junctions](docs/overlays.md) when symbolic links are unavailable. |

```mermaid
flowchart LR
    U["You"] --> TL["Tech Lead"]
    M["Routing records"] --> TL
    TL --> W["Writer"]
    TL --> R["Cross-family reviewer"]
    W -->|"Result file + hc send callback"| TL
    R -->|"Result file + hc send callback"| TL
    TL --> V["Read back results<br/>and verify scope"]
    V --> A["gongyu ledger assess<br/>with --scope-clean"]
    TL -->|"Before a gated action"| G["Owner approval of the delivery<br/>and its binding"]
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

Hand one-shot onboarding to your favorite lead-capable coding CLI (`claude`, `agy`, `codex`, or `copilot`):

> Ask your coding agent to run `gongyu show docs/setup.md`, follow [the setup guide](docs/setup.md), and confirm your harness scope and Tech Leads before applying changes.

Or run the flow directly. Resolve any issues and repeat the preview. After owner approval, use the exact apply command from `Next:` to keep the reviewed scope.

```sh
gongyu apply --dry-run      # Preview planned writes (no managed installation writes)
# Run the approved apply command from Next
gongyu config lead add --harness <harness> --model "<verified-model>" --effort default --actor owner
# Complete the overlay, launch assets, and permissions in docs/setup.md
gongyu doctor --strict      # Confirm convergence and print launch commands
```

---

## CLI Reference

See [output modes and redirection](docs/advanced.md#cli-output-modes-and-redirection) for verbose output, color, and piping rules.

| Command | Purpose |
| --- | --- |
| `gongyu doctor` | Checks tool readiness, path conflicts, your local config, and static convergence of the installed files without writing managed files. Reports the routing history separately. On static convergence, prints one `Launch:` line per lead (`launch_commands` in JSON) (`--strict`, `--probe-versions`, `--json`). |
| `gongyu apply` | Two-phase (`preflight -> apply`) idempotent installation, trimmed overlay/ledger scaffolding, Windows NTFS directory junction fallback, and role compilation (`--dry-run`, `--check`, `--update-core`, `--runtime herdr`, `--runtime none`). |
| `gongyu ledger <subcommand>` | Dynamic `(harness, route, model, effort) x role` SQLite ledger and Routing Matrix (`assign`, `assess`, `decide`, `matrix`, `open`). The Markdown snapshot is capped at 6,000 UTF-8 bytes. Use `matrix --all-routes` to include historical routes and `log` to read events. Use `gongyu ledger <subcommand> --json` for JSON. |
| `gongyu ledger agent` | Shows read-only agent cards by attempt ID or by harness and model. |
| `gongyu config route` | Records one channel per harness per machine. The owner configures the channel in the harness. Gongyu cannot use two channels for one harness at once. See [routes](docs/usage.md#harness-routes). |
| `gongyu config lead add` / `remove` | Registers, replaces, or removes a Tech Lead for one harness. Requires `--actor owner`. List registrations with `gongyu config show`. |
| `gongyu config worker add\|remove` | Maintains the worker list for Herdr templates. Read it with `gongyu config show`. |
| `gongyu uninstall` | Removes verified roles, core assets, `dispatch-brief` and `harness-probe` links or junctions, recorded Herdr launch assets, and the installation record. Preserves `~/.agents/local/`, personal configs, and legacy Herdr skills (`--dry-run`, `--json`). See [ownership](docs/overlays.md). |
| `gongyu show [ASSET] [--raw]` | List bundled assets or print one by full ID or unique short name (for example, `setup`). Use `--raw` for the original bytes on a terminal. |

---

## How the Files Fit Together

| Path / Asset | Purpose |
| --- | --- |
| [Tech Lead policy](roles/tech-lead.md) | Upstream orchestration rules installed to `~/.agents/sources/tech-lead.md`. |
| [Local overlay starter](roles/local-tech-lead.md.template) | Owner-maintained prose in `~/.agents/local/tech-lead.md`. |
| `local/ledger.db` & `local/matrix.md` | SQLite ledger and Routing Matrix snapshot (capped at 6,000 UTF-8 bytes), managed via `gongyu ledger`. Task artifacts live in `local/runs/`. |
| [Dispatch checklist](skills/dispatch-brief/SKILL.md) | Pre-dispatch and post-run verification skill (`dispatch-brief`), installed under `~/.agents/skills/` and linked for selected Claude Code and Antigravity harnesses. |
| [Harness probe](skills/harness-probe/SKILL.md) | Route and capability verification skill (`harness-probe`), installed under `~/.agents/skills/` and linked for selected Claude Code and Antigravity harnesses. |
| [Herdr assets](herdr/) | Source files for generated Herdr launch assets and an example Core setting. |

---

## Guides

- [Setup guide](docs/setup.md) — Linear installation checklist and Windows directory junction support.
- [Usage and smoke test](docs/usage.md) — Launch commands, 1-minute workspace-read-only smoke test, capability routing prompts, and `gongyu ledger` loop.
- [Methodology](docs/methodology.md) — Architecture, agent qualification, parallel work rules, controlled trials, and local history.
- [Permissions and safety](docs/permissions-and-safety.md) — Platform containment, approval and prompt inspection rules, untrusted input, and reference harness configs.
- [Installation ownership](docs/overlays.md) — Static vs. dynamic file ownership, read-only role targets, and safe uninstall.
- [Advanced setup and removal](docs/advanced.md) — Herdr GUI templates, shell shortcuts, custom homes, and cleanup.
