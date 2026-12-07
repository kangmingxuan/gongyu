#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(CDPATH='' cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
INSTALLER="$REPO_ROOT/scripts/install.sh"

# Syntax check
bash -n "$INSTALLER"

SCRATCH="$(mktemp -d)"
SCRATCH="$(CDPATH='' cd -P -- "$SCRATCH" && pwd -P)"
cleanup() {
  chmod -R u+w -- "$SCRATCH" 2>/dev/null || true
  rm -rf -- "$SCRATCH"
}
trap cleanup EXIT

FAKE_BIN="$SCRATCH/bin"
mkdir -p -- "$FAKE_BIN"

cat > "$FAKE_BIN/copilot" <<'EOF'
#!/usr/bin/env bash
echo "copilot 1.0.0"
EOF
cat > "$FAKE_BIN/codex" <<'EOF'
#!/usr/bin/env bash
echo "codex 1.0.0"
EOF
cat > "$FAKE_BIN/claude" <<'EOF'
#!/usr/bin/env bash
echo "claude 1.0.0"
EOF
cat > "$FAKE_BIN/agy" <<'EOF'
#!/usr/bin/env bash
echo "agy 1.0.0"
EOF
cat > "$FAKE_BIN/hc" <<'EOF'
#!/usr/bin/env bash
printf '# hc manual\nUsage text\n'
EOF
cat > "$FAKE_BIN/herdr-app" <<'EOF'
#!/usr/bin/env bash
printf '# herdr-app manual\nUsage text\n'
EOF
chmod +x "$FAKE_BIN"/*

TEST_PATH="$FAKE_BIN:$PATH"

fail() {
  echo "ASSERTION FAILED: $1" >&2
  exit 1
}

# Test 1: Dry-run writes zero files and never invokes mktemp; relative script invocation survives populated CDPATH
HOME1="$SCRATCH/home1"
DRY_TMP="$SCRATCH/dry-tmp"
DRY_BIN="$SCRATCH/dry-bin"
CDPATH_TRAP="$SCRATCH/cdpath-trap"
mkdir -p -- "$HOME1" "$DRY_TMP" "$DRY_BIN" "$CDPATH_TRAP/scripts"
cat > "$DRY_BIN/mktemp" <<'EOF'
#!/usr/bin/env bash
echo "ERROR: mktemp must not be called during --dry-run" >&2
exit 99
EOF
chmod +x "$DRY_BIN/mktemp"
(
  cd -- "$REPO_ROOT"
  CDPATH="$CDPATH_TRAP" TMPDIR="$DRY_TMP" HOME="$HOME1" PATH="$DRY_BIN:$TEST_PATH" bash scripts/install.sh --harnesses copilot,codex --dry-run >/dev/null
)
[[ -z "$(ls -A "$HOME1")" ]] || fail "dry-run must write zero files in HOME"
[[ -z "$(ls -A "$DRY_TMP")" ]] || fail "dry-run must write zero temp files in TMPDIR"

# Test 2: Real apply with --harnesses copilot,codex --skip-herdr
HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr >/dev/null
[[ -f "$HOME1/.agents/AGENTS.md" ]] || fail "AGENTS.md missing"
[[ -f "$HOME1/.agents/agents/tech-lead.md" ]] || fail "tech-lead.md missing"
[[ -f "$HOME1/.agents/local/dispatch-log.md" ]] || fail "dispatch-log.md missing"
[[ -d "$HOME1/.agents/local/runs" ]] || fail "local/runs missing"
[[ -L "$HOME1/.copilot/copilot-instructions.md" ]] || fail "copilot symlink missing"
[[ -L "$HOME1/.codex/AGENTS.md" ]] || fail "codex symlink missing"
[[ ! -e "$HOME1/.claude" && ! -L "$HOME1/.claude" ]] || fail "unselected .claude must not be created"
[[ ! -e "$HOME1/.gemini" && ! -L "$HOME1/.gemini" ]] || fail "unselected .gemini must not be created"
[[ ! -e "$HOME1/.agents/skills/hc" && ! -L "$HOME1/.agents/skills/hc" ]] || fail "--skip-herdr must not generate hc manual"

# Test 3: Idempotent rerun preserves dispatch-log.md
printf '\nCustom entry\n' >> "$HOME1/.agents/local/dispatch-log.md"
HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr >/dev/null
grep -q "Custom entry" "$HOME1/.agents/local/dispatch-log.md" || fail "dispatch-log.md not preserved"

# Test 4: Real apply with --harnesses claude,agy links canonical tech-lead/agent.md, generates Herdr manuals & preserves exact BOM/CRLF CLAUDE.md bytes
HOME2="$SCRATCH/home2"
mkdir -p -- "$HOME2/.claude"
python3 - "$HOME2/.claude/CLAUDE.md" <<'PY'
import pathlib, sys
pathlib.Path(sys.argv[1]).write_bytes(b'\xef\xbb\xbf# Local Claude\r\nKeep line 1.\r\nKeep line 2.\r\n')
PY
HOME="$HOME2" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,agy >/dev/null
[[ -f "$HOME2/.agents/skills/hc/SKILL.md" ]] || fail "hc manual not generated"
[[ -f "$HOME2/.agents/skills/herdr-app/SKILL.md" ]] || fail "herdr-app manual not generated"
[[ -L "$HOME2/.gemini/config/agents/tech-lead/agent.md" ]] || fail "agy canonical tech-lead/agent.md not linked"
[[ -L "$HOME2/.claude/skills/hc" ]] || fail "claude hc skill not linked"
[[ -L "$HOME2/.gemini/config/skills/herdr-app" ]] || fail "agy herdr-app skill not linked"
python3 - "$HOME2/.claude/CLAUDE.md" <<'PY'
import pathlib, sys
raw = pathlib.Path(sys.argv[1]).read_bytes()
expected = b'\xef\xbb\xbf@~/.agents/AGENTS.md\r\n\r\n# Local Claude\r\nKeep line 1.\r\nKeep line 2.\r\n'
assert raw == expected, f"Unexpected full bytes: {raw!r} != {expected!r}"
PY

# Test 5: --skip-herdr omits BOTH hc and herdr-app links (neither files nor dangling symlinks) when both manuals exist
HOME3="$SCRATCH/home3"
for skill in hc herdr-app; do
  mkdir -p -- "$HOME3/.agents/skills/$skill"
  printf '# existing %s\n' "$skill" > "$HOME3/.agents/skills/$skill/SKILL.md"
done
out3="$(HOME="$HOME3" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,agy --skip-herdr)"
for rel in .claude/skills/hc .claude/skills/herdr-app .gemini/config/skills/hc .gemini/config/skills/herdr-app; do
  [[ ! -e "$HOME3/$rel" && ! -L "$HOME3/$rel" ]] || fail "--skip-herdr must leave $rel absent"
done
[[ "$out3" != *"herdr-core/config.toml"* ]] || fail "--skip-herdr footer must omit Herdr setup line"

# Test 6: Destination symlink at ~/.agents/AGENTS.md rejected even with --force-core
HOME4="$SCRATCH/home4"
mkdir -p -- "$HOME4/.agents"
printf 'do-not-touch' > "$SCRATCH/decoy.txt"
ln -s -- "$SCRATCH/decoy.txt" "$HOME4/.agents/AGENTS.md"
if HOME="$HOME4" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --force-core >/dev/null 2>&1; then
  fail "symlink at AGENTS.md destination must fail even with --force-core"
fi
[[ "$(cat "$SCRATCH/decoy.txt")" == "do-not-touch" ]] || fail "decoy file modified"
[[ ! -e "$HOME4/.copilot" && ! -L "$HOME4/.copilot" ]] || fail "zero writes must occur after preflight abort"

# Test 7: Symlinked pre-existing ~/.agents/skills/hc directory rejected in preflight even with --skip-skills-gen
HOME5="$SCRATCH/home5"
mkdir -p -- "$HOME5/.agents/skills" "$SCRATCH/ext-hc"
printf '# external\n' > "$SCRATCH/ext-hc/SKILL.md"
ln -s -- "$SCRATCH/ext-hc" "$HOME5/.agents/skills/hc"
if HOME="$HOME5" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,agy --skip-skills-gen >/dev/null 2>&1; then
  fail "symlinked ~/.agents/skills/hc must fail preflight even with --skip-skills-gen"
fi
[[ ! -e "$HOME5/.claude" && ! -L "$HOME5/.claude" ]] || fail "zero writes after symlinked skill source abort"

# Test 8: Case-variant @~/.agents/agents.md is NOT treated as already imported
HOME6="$SCRATCH/home6"
mkdir -p -- "$HOME6/.claude"
printf '@~/.agents/agents.md\n# Note\n' > "$HOME6/.claude/CLAUDE.md"
HOME="$HOME6" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude --skip-herdr >/dev/null
python3 - "$HOME6/.claude/CLAUDE.md" <<'PY'
import pathlib, sys
raw = pathlib.Path(sys.argv[1]).read_bytes()
expected = b'@~/.agents/AGENTS.md\n\n@~/.agents/agents.md\n# Note\n'
assert raw == expected, f"Expected exact prepend on case-variant import, got {raw!r}"
PY

# Test 9: Invalid HOME values (empty, relative, root alias '/.', symlinked ancestor) and invalid --harnesses fail cleanly
if HOME="" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "empty HOME must be rejected"
fi
if HOME="relative/home" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "relative HOME must be rejected"
fi
if HOME="/." PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "root alias HOME '/.' must be rejected"
fi
mkdir -p -- "$SCRATCH/real-parent/leaf"
ln -s -- "$SCRATCH/real-parent" "$SCRATCH/sym-parent"
if HOME="$SCRATCH/sym-parent/leaf" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "HOME reached through a symlink ancestor must be rejected"
fi
for bad_args in \
  "--harnesses copilot --all-harnesses --dry-run" \
  "--harnesses bogus --dry-run" \
  "--harnesses copilot,,codex --dry-run"
do
  # shellcheck disable=SC2086
  if HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" $bad_args >/dev/null 2>&1; then
    fail "expected failure for: $bad_args"
  fi
done

echo "BASH INSTALLER TESTS OK (9/9 passed)"
