# Gongyu (攻玉)

Gongyu installs a Tech Lead role for Claude Code, Antigravity (`agy`), Codex CLI, and GitHub Copilot CLI. The lead can dispatch persistent workers inside Herdr GUI and ask a different model family to review a change. The name comes from the proverb “他山之石，可以攻玉”.

## Install and start

Gongyu requires Python 3.11 or later and has zero runtime dependencies. Install the release wheel in a tool environment. From the directory containing the wheel, run:

```sh
uv tool install ./gongyu-0.6.2-py3-none-any.whl
gongyu show docs/setup.md
gongyu doctor
```

Ask your coding agent to run `gongyu show docs/setup.md`, follow [the setup guide](docs/setup.md), and confirm the scope with you before applying changes. Or run it directly: preview with `gongyu apply --dry-run`, install with `gongyu apply`, complete your local bindings, and verify with `gongyu doctor --strict`. Use `gongyu show` to list all bundled guides and templates.

To remove an installation, preview the paths with `gongyu uninstall --dry-run`. Run `gongyu uninstall` with the same home options. Gongyu preserves your local bindings and dispatch history.

## How the files fit together

| Source | Installed purpose |
| --- | --- |
| [Tech Lead policy](roles/tech-lead.md) | `~/.agents/sources/tech-lead.md` supplies the common role instructions. |
| [Local bindings starter](roles/local-tech-lead.md.template) | The owner records verified models, capabilities, and the primary lead in `~/.agents/local/tech-lead.md`. |
| [Dispatch checklist](skills/dispatch-brief/SKILL.md) | The installed skill guides each worker brief. |
| `gongyu apply` | Combines the policy and local bindings into each selected harness's read-only role. Saves the logical selection in `~/.agents/gongyu.json`. |
| [Herdr assets](herdr/) | Optional examples for worker templates and GUI launcher entries. |

Global instructions and role bindings belong to the owner. Launch the Tech Lead explicitly. Use ordinary harness sessions for workers. Select `--runtime none` for roles only.

## Guides

- [Setup guide](docs/setup.md)
- [Usage and smoke test](docs/usage.md)
- [Installation ownership](docs/overlays.md)
- [Permissions and safety](docs/permissions-and-safety.md)
- [Review and Shadow Trials](docs/methodology.md)
- [Custom homes, launcher setup, and removal](docs/advanced.md)
