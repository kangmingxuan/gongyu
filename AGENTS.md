# Repository instructions

Gongyu is a public project for cross-family orchestration. Use American English throughout the repository. Only the project name and the Chinese proverb in the README may use Chinese text.

- Keep credentials, private hosts, internal tools, personal aliases, and unreleased model names out of public files.
- Use semantic placeholders in starter templates and documentation. Keep `roles/tech-lead.md` free of placeholders.
- Keep runtime dependencies empty. Keep the CLI behavior consistent on Windows, macOS, and Linux.
- Maintain a single source for the assets in `roles/`, `skills/`, `herdr/`, `docs/`, and `START-HERE.md`. Check wheel and source-distribution parity when changing an asset.
- Run `python -B tests/test_hygiene.py` and `python -B -m unittest -v` before committing. The wheel test needs uv or the Python build frontend.
