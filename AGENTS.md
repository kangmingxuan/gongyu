# Repository instructions

Gongyu is a public project for cross-family orchestration. Use American English throughout the repository. Only the project name and the Chinese proverb in the README may use Chinese text.

- Keep credentials, private hosts, internal tools, personal aliases, and unreleased model names out of public files.
- Use semantic placeholders in starter templates and documentation. Keep `roles/tech-lead.md` free of placeholders.
- Allow only the pure-Python `rich>=13.7` runtime dependency. Import it lazily for human terminal output. Keep CLI behavior consistent on Windows, macOS, and Linux.
- Maintain a single source for each asset in `roles/`, `skills/`, `herdr/`, and `docs/`, and for each shared vocabulary or policy value. Never treat generated assets or snapshots as authoritative sources. Check wheel and source-distribution parity when changing an asset.
- Keep one current CLI and JSON contract. Reject retired commands and flags with exit code 2 and a hint. Update every affected consumer in the same change.
  Check: Which test fails if a consumer still expects the old contract?
- Migrate supported `ledger.db` schemas forward on write and verify the result. Reject unsupported local state with a recovery hint. Delete audit rows only through an owner-approved command that archives them first.
  Check: Does a failed or unsupported upgrade leave the original records intact?
- Run `python -B tests/test_hygiene.py` and `python -B -m unittest -v` before committing. The wheel test needs uv or the Python build frontend.
