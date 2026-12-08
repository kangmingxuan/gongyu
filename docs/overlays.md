# Layering Personal and Team Overlays

Gongyu is designed as a clean, public upstream **core**. Keep machine-specific preferences and private company or team rules in thin overlays outside this repository so you can pull upstream improvements without leaking private data or maintaining forked copies.

## What Belongs Where

| Layer | Location | Examples |
| --- | --- | --- |
| **Upstream Core (public)** | This `gongyu` repository -> installed into `~/.agents/` | `AGENTS.md`, `sources/tech-lead.md` rules, `scripts/sync-tech-lead.py`, `dispatch-brief`, `maintain-local-ai-tools`, generic `herdr/templates/*.md.template`, cross-platform installers |
| **Machine-Local State (never shared)** | `~/.agents/local/` | `dispatch-log.md`, `runs/<YYYY-MM-DD>-<topic>/`, local Role Matrix counts (`n`), local `herdr-core/templates/<harness>-<model ID>-<effort>.md`, `herdr-app/settings.json` & `programs.json` |
| **Personal Overlay (optional, private)** | Local edits or your personal dotfiles overlay (for example, `oh-my-devenv`) | Preferred conversation language, default browser/profile preference, personal shell shortcuts (`cltl` / `atl` / `ctl`), local sandbox opt-ins |
| **Team / Enterprise Overlay (optional, private)** | Internal team repo or private onboarding pack | Internal MCP server configurations, corporate proxy/routing tools, managed package or PowerShell repository rules, internal VM/image setup guides, team-specific skills |

## Recommended Workflow for Personal Preferences

1. Install Gongyu's core with `scripts/install.sh` or `scripts/install.ps1`.
2. Keep machine-specific model IDs, `n` counts, and delegation choices in your installed `~/.agents/sources/tech-lead.md` (the installer preserves differing regular files unless `--force-core` / `-ForceCore` is passed), then re-run `~/.agents/scripts/sync-tech-lead.py --only <approved-harnesses>` (omit `--only` only when all four harnesses are approved; see [START-HERE.md](../START-HERE.md)) to refresh the read-only per-harness copies.
3. Put personal shell shortcuts (`cltl`, `atl`, `ctl`) in your local shell overlay (for example, `~/.zshrc.local`, `$PROFILE`, or `~/.config/oh-my-devenv/`).

## Recommended Workflow for Private Team Packs

When distributing Gongyu inside a company or team:

1. Start from a pinned Gongyu commit or release tag for `core/`, `herdr/`, and `scripts/`.
2. Add your internal team docs (for example, internal VM setup or internal MCP registration) as separate files alongside Gongyu's core instead of mixing internal names into upstream Gongyu files.
3. Keep all internal host names, internal MCP server names, and internal model routes strictly inside the private team overlay.
4. Contribute general improvements (installer fixes, cross-platform edge cases, methodology refinements, new generic harness templates) back to `gongyu`.
