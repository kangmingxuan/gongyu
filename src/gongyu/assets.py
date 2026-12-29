"""Read the same catalog from an installed distribution or a source checkout."""

from difflib import get_close_matches
from importlib.resources import files
from pathlib import Path, PurePosixPath

CORE = {
    "sources/tech-lead.md": "roles/tech-lead.md",
    "skills/dispatch-brief/SKILL.md": "skills/dispatch-brief/SKILL.md",
    "skills/harness-probe/SKILL.md": "skills/harness-probe/SKILL.md",
}

HERDR_WORKER_BODY = "herdr/templates/worker-body.md"

CATALOG = {
    "docs/setup.md": "Follow the installation checklist.",
    "docs/json.md": "Read the JSON report contract.",
    "docs/usage.md": "Launch the Tech Lead, run the smoke test, and start daily tasks.",
    "docs/overlays.md": "Identify managed files and owner-local bindings.",
    "docs/permissions-and-safety.md": "Check permissions before a dispatch.",
    "docs/methodology.md": "Select workers and verify their results.",
    "docs/advanced.md": "Configure launcher entries, templates, and custom homes.",
    "roles/tech-lead.md": "Portable Tech Lead policy.",
    "roles/local-tech-lead.md.template": "Starter for machine-local Tech Lead prose.",
    "skills/dispatch-brief/SKILL.md": "Checklist for worker briefs.",
    "skills/harness-probe/SKILL.md": "Verify the harness route and capabilities before recording tags.",
    "herdr/config.toml": "Herdr Core configuration example.",
    "herdr/programs.json.template": "Herdr GUI launcher menu starter.",
    "herdr/templates/agy.md.template": "Antigravity worker template.",
    "herdr/templates/claude.md.template": "Claude worker template.",
    "herdr/templates/codex.md.template": "Codex worker template.",
    "herdr/templates/copilot.md.template": "Copilot worker template.",
    "herdr/templates/kimi.md.template": "Kimi worker template.",
    HERDR_WORKER_BODY: "Shared instructions for Herdr worker templates.",
}


class UnknownAsset(ValueError):
    """The supplied name does not identify a public asset."""

    def __init__(self, name, matches=()):
        if matches:
            super().__init__(f"Ambiguous asset name {name!r}. Use one of: " + ", ".join(matches))
            self.suggestions = []
            return
        super().__init__(f"Unknown asset ID: {name!r}. Run 'gongyu show' to list assets.")
        self.suggestions = get_close_matches(name, CATALOG.keys() | {short_name(k) for k in CATALOG}, n=1)


def short_name(asset_id):
    path = PurePosixPath(asset_id.removesuffix(".template"))
    if path.parts[0] == "skills" and path.name == "SKILL.md":
        return path.parent.name
    return path.stem


def resolve(name):
    if name in CATALOG:
        return name
    matches = [key for key in CATALOG if short_name(key) == name]
    if len(matches) != 1:
        raise UnknownAsset(name, matches)
    return matches[0]


def read(asset_id: str) -> bytes:
    if asset_id not in CATALOG:
        raise UnknownAsset(asset_id)
    root = files("gongyu").joinpath("_assets")
    if not root.is_dir():
        source = Path(__file__).resolve().parent
        if source.parent.name != "src" or not (source.parents[1] / "pyproject.toml").is_file():
            raise FileNotFoundError("The installed Gongyu asset directory is missing.")
        root = source.parents[1]
    data = root.joinpath(*asset_id.split("/")).read_bytes()
    if asset_id.startswith("herdr/templates/") and asset_id.endswith(".md.template"):
        data += root.joinpath(*HERDR_WORKER_BODY.split("/")).read_bytes()
    return data
