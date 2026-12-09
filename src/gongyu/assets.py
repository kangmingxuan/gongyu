"""Read the same catalog from an installed distribution or a source checkout."""

from importlib.resources import files
from pathlib import Path

CATALOG = {
    "docs/setup.md": "Follow the four setup phases.",
    "docs/usage.md": "Launch the Tech Lead, run the smoke test, and start daily tasks.",
    "docs/overlays.md": "Identify managed files and owner-local bindings.",
    "docs/permissions-and-safety.md": "Check permissions before a dispatch.",
    "docs/methodology.md": "Select workers and verify their results.",
    "docs/advanced.md": "Configure launcher entries, templates, and custom homes.",
    "roles/tech-lead.md": "Portable Tech Lead policy.",
    "roles/local-tech-lead.md.template": "Starter for machine-local bindings.",
    "skills/dispatch-brief/SKILL.md": "Checklist for worker briefs.",
    "herdr/config.toml": "Herdr Core configuration example.",
    "herdr/programs.json.template": "Herdr GUI launcher menu starter.",
    "herdr/templates/agy.md.template": "Antigravity worker template.",
    "herdr/templates/claude.md.template": "Claude worker template.",
    "herdr/templates/codex.md.template": "Codex worker template.",
    "herdr/templates/copilot.md.template": "Copilot worker template.",
}


class UnknownAsset(ValueError):
    """The supplied name does not identify a public asset."""


def read(asset_id: str) -> bytes:
    if asset_id not in CATALOG:
        raise UnknownAsset(f"Unknown asset ID: {asset_id!r}. Run 'gongyu show' to list assets.")
    root = files("gongyu").joinpath("_assets")
    if not root.is_dir():
        source = Path(__file__).resolve().parent
        if source.parent.name != "src" or not (source.parents[1] / "pyproject.toml").is_file():
            raise FileNotFoundError("The installed Gongyu asset directory is missing.")
        root = source.parents[1]
    return root.joinpath(*asset_id.split("/")).read_bytes()
