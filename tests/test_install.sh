#!/usr/bin/env bash
set -euo pipefail

unset CODEX_HOME COPILOT_HOME

REPO_ROOT="$(CDPATH='' cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
INSTALLER="$REPO_ROOT/scripts/install.sh"

# Syntax check
bash -n "$INSTALLER"

SCRATCH="$(mktemp -d)"
SCRATCH="$(CDPATH='' cd -P -- "$SCRATCH" && pwd -P)"
cleanup() {
  chmod -R u+w "$SCRATCH" 2>/dev/null || true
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

# Test 2: Real apply with --harnesses copilot,codex --skip-herdr creates zero global files and zero symlinks
HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr >/dev/null
[[ ! -e "$HOME1/.agents/AGENTS.md" && ! -L "$HOME1/.agents/AGENTS.md" ]] || fail "Option 2A must not create ~/.agents/AGENTS.md"
[[ ! -e "$HOME1/.agents/sources/global.md" && ! -L "$HOME1/.agents/sources/global.md" ]] || fail "Option 2A must not install sources/global.md"
[[ ! -e "$HOME1/.agents/skills/maintain-local-ai-tools" ]] || fail "Option 2A must not install maintain-local-ai-tools"
[[ -f "$HOME1/.agents/sources/tech-lead.md" ]] || fail "sources/tech-lead.md missing"
[[ -f "$HOME1/.agents/skills/dispatch-brief/SKILL.md" ]] || fail "skills/dispatch-brief/SKILL.md missing"
[[ -f "$HOME1/.agents/scripts/sync.py" && -x "$HOME1/.agents/scripts/sync.py" ]] || fail "executable scripts/sync.py missing"
[[ -f "$HOME1/.agents/scripts/audit.py" && -x "$HOME1/.agents/scripts/audit.py" ]] || fail "executable scripts/audit.py missing"
[[ -f "$HOME1/.agents/local/dispatch-log.md" ]] || fail "dispatch-log.md missing"
[[ -d "$HOME1/.agents/local/runs" ]] || fail "local/runs missing"
[[ ! -e "$HOME1/.copilot/copilot-instructions.md" && ! -L "$HOME1/.copilot/copilot-instructions.md" ]] || fail "Option 2A must not create copilot-instructions.md"
[[ -f "$HOME1/.copilot/agents/tech-lead.agent.md" && ! -L "$HOME1/.copilot/agents/tech-lead.agent.md" ]] || fail "copilot generated regular tech-lead.agent.md missing"
[[ ! -e "$HOME1/.codex/AGENTS.md" && ! -L "$HOME1/.codex/AGENTS.md" ]] || fail "Option 2A must not create .codex/AGENTS.md"
[[ -f "$HOME1/.codex/tech-lead.config.toml" && ! -L "$HOME1/.codex/tech-lead.config.toml" ]] || fail "codex generated regular tech-lead.config.toml missing"
[[ -z "$(find "$HOME1" -type l)" ]] || fail "copilot,codex --skip-herdr must create zero symlinks"
HOME="$HOME1" python3 -B "$HOME1/.agents/scripts/sync.py" --home "$HOME1" --only codex,copilot --check >/dev/null || fail "sync.py --check failed for codex,copilot"
[[ ! -e "$HOME1/.claude" && ! -L "$HOME1/.claude" ]] || fail "unselected .claude must not be created"
[[ ! -e "$HOME1/.gemini" && ! -L "$HOME1/.gemini" ]] || fail "unselected .gemini must not be created"
[[ ! -e "$HOME1/.agents/skills/hc" && ! -L "$HOME1/.agents/skills/hc" ]] || fail "--skip-herdr must not generate hc manual"

# Test 3: Idempotent rerun preserves dispatch-log.md
printf '\nCustom entry\n' >> "$HOME1/.agents/local/dispatch-log.md"
HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr >/dev/null
grep -q "Custom entry" "$HOME1/.agents/local/dispatch-log.md" || fail "dispatch-log.md not preserved"

# Test 4: Real apply with --harnesses claude,agy generates tech-lead + Herdr manuals, leaves user-owned global configs & third-party skills 100% byte-identical (even read-only CLAUDE.md), and passes audit.py --strict
HOME2="$SCRATCH/home2"
mkdir -p -- "$HOME2/.agents/skills/maintain-local-ai-tools" "$HOME2/.claude" "$HOME2/.gemini" "$HOME2/.codex" "$HOME2/.copilot"
python3 - "$HOME2" <<'PY'
import pathlib, sys
h = pathlib.Path(sys.argv[1])
(h / ".agents/AGENTS.md").write_bytes(b"# Personal Global Rules\n\nOwned by dotfiles.\n")
(h / ".claude/CLAUDE.md").write_bytes(b"\xef\xbb\xbf# Local Claude\r\nKeep line 1.\r\nKeep line 2.\r\n")
(h / ".gemini/AGENTS.md").write_bytes(b"# Personal Gemini Rules\n")
(h / ".codex/AGENTS.md").write_bytes(b"# Personal Codex Rules\n")
(h / ".copilot/copilot-instructions.md").write_bytes(b"# Personal Copilot Rules\n")
(h / ".agents/skills/maintain-local-ai-tools/SKILL.md").write_bytes(b"# Third-party maintenance skill\n")
PY
chmod 0444 "$HOME2/.claude/CLAUDE.md"
HOME="$HOME2" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,agy >/dev/null
[[ -f "$HOME2/.agents/skills/hc/SKILL.md" ]] || fail "hc manual not generated"
[[ -f "$HOME2/.agents/skills/herdr-app/SKILL.md" ]] || fail "herdr-app manual not generated"
[[ -f "$HOME2/.gemini/config/agents/tech-lead.md" && ! -L "$HOME2/.gemini/config/agents/tech-lead.md" ]] || fail "agy generated regular tech-lead.md missing"
[[ -f "$HOME2/.claude/agents/tech-lead.md" && ! -L "$HOME2/.claude/agents/tech-lead.md" ]] || fail "claude generated regular tech-lead.md missing"
HOME="$HOME2" python3 -B "$HOME2/.agents/scripts/sync.py" --home "$HOME2" --only claude,agy --check >/dev/null || fail "sync.py --check failed for claude,agy"
[[ -L "$HOME2/.claude/skills/dispatch-brief" ]] || fail "claude dispatch-brief skill not linked"
[[ -L "$HOME2/.claude/skills/hc" ]] || fail "claude hc skill not linked"
[[ -L "$HOME2/.gemini/config/skills/herdr-app" ]] || fail "agy herdr-app skill not linked"
cat > "$HOME2/.agents/local/tech-lead.md" <<'EOF'
# Machine-Local Tech Lead Bindings

## Active Matrix

- **Primary Tech Lead**: `claude` · `test-model`

| Agent · model | Use | Status | n | Basis |
| --- | --- | --- | --- | --- |
| `claude` · `test-model` (`high`) | Tech Lead carrier | `assigned` | 0 | Test |
EOF
HOME="$HOME2" python3 -B "$HOME2/.agents/scripts/sync.py" --home "$HOME2" --only claude,agy >/dev/null
HOME="$HOME2" python3 -B "$REPO_ROOT/core/scripts/audit.py" --repo "$REPO_ROOT" --home "$HOME2" --harnesses claude,agy --strict >/dev/null || fail "audit.py --strict failed on converged HOME2 with user-owned global configs and third-party skills"
python3 - "$HOME2" <<'PY'
import pathlib, sys
h = pathlib.Path(sys.argv[1])
checks = {
    ".agents/AGENTS.md": b"# Personal Global Rules\n\nOwned by dotfiles.\n",
    ".claude/CLAUDE.md": b"\xef\xbb\xbf# Local Claude\r\nKeep line 1.\r\nKeep line 2.\r\n",
    ".gemini/AGENTS.md": b"# Personal Gemini Rules\n",
    ".codex/AGENTS.md": b"# Personal Codex Rules\n",
    ".copilot/copilot-instructions.md": b"# Personal Copilot Rules\n",
    ".agents/skills/maintain-local-ai-tools/SKILL.md": b"# Third-party maintenance skill\n",
}
for rel, expected in checks.items():
    got = (h / rel).read_bytes()
    assert got == expected, f"{rel} was modified: {got!r} != {expected!r}"
PY
chmod 0644 "$HOME2/.claude/CLAUDE.md"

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

# Test 6: Destination symlink at ~/.copilot/agents/tech-lead.agent.md rejected even with --force-core (zero writes)
HOME4="$SCRATCH/home4"
mkdir -p -- "$HOME4/.copilot/agents"
printf 'do-not-touch' > "$SCRATCH/decoy.txt"
ln -s -- "$SCRATCH/decoy.txt" "$HOME4/.copilot/agents/tech-lead.agent.md"
if HOME="$HOME4" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --force-core >/dev/null 2>&1; then
  fail "symlink at tech-lead.agent.md destination must fail even with --force-core"
fi
[[ "$(cat "$SCRATCH/decoy.txt")" == "do-not-touch" ]] || fail "decoy file modified"
[[ ! -e "$HOME4/.agents" && ! -L "$HOME4/.agents" ]] || fail "zero writes must occur after preflight abort"

# Test 7: Symlinked pre-existing ~/.agents/skills/hc directory rejected in preflight even with --skip-skills-gen
HOME5="$SCRATCH/home5"
mkdir -p -- "$HOME5/.agents/skills" "$SCRATCH/ext-hc"
printf '# external\n' > "$SCRATCH/ext-hc/SKILL.md"
ln -s -- "$SCRATCH/ext-hc" "$HOME5/.agents/skills/hc"
if HOME="$HOME5" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,agy --skip-skills-gen >/dev/null 2>&1; then
  fail "symlinked ~/.agents/skills/hc must fail preflight even with --skip-skills-gen"
fi
[[ ! -e "$HOME5/.claude" && ! -L "$HOME5/.claude" ]] || fail "zero writes after symlinked skill source abort"

# Test 8: 0-harness auto-detect installs core files cleanly in both --dry-run and apply without invoking sync.py
HOME6="$SCRATCH/home6"
MIN_BIN="$SCRATCH/min-bin"
mkdir -p -- "$HOME6" "$MIN_BIN"
for tool in python3 bash awk sed grep tr mkdir cp rm mv ln chmod cat env ls head tail wc uname dirname basename mktemp touch cmp cygpath; do
  if p="$(command -v "$tool" 2>/dev/null || true)" && [[ -n "$p" ]]; then
    ln -s -- "$p" "$MIN_BIN/$tool"
  fi
done
HOME="$HOME6" PATH="$MIN_BIN" bash "$INSTALLER" --skip-herdr --dry-run >/dev/null || fail "0-harness auto-detect dry-run failed"
[[ -z "$(ls -A "$HOME6")" ]] || fail "0-harness dry-run must write zero files"
out6="$(HOME="$HOME6" PATH="$MIN_BIN" bash "$INSTALLER" --skip-herdr)"
[[ -f "$HOME6/.agents/sources/tech-lead.md" ]] || fail "0-harness apply missing sources/tech-lead.md"
[[ -f "$HOME6/.agents/local/dispatch-log.md" ]] || fail "0-harness apply missing dispatch-log.md"
[[ ! -e "$HOME6/.claude" && ! -e "$HOME6/.gemini" && ! -e "$HOME6/.codex" && ! -e "$HOME6/.copilot" ]] || fail "0-harness apply must not create any harness directory"
[[ "$out6" != *"--only "* ]] || fail "0-harness output must not print empty --only sync command"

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

# Test 10: Local tech-lead overlay survives --force-core updates and differing upstream core files fail Phase 1 without --force-core
printf '# Machine-Local Tech Lead Bindings\n\n- local-customization (n=3)\n' > "$HOME1/.agents/local/tech-lead.md"
HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr >/dev/null
grep -q "local-customization (n=3)" "$HOME1/.copilot/agents/tech-lead.agent.md" || fail "local/tech-lead.md not composed into copilot copy"
grep -q "local-customization (n=3)" "$HOME1/.codex/tech-lead.config.toml" || fail "local/tech-lead.md not composed into codex copy"

printf '\n# upstream drift\n' >> "$HOME1/.agents/skills/dispatch-brief/SKILL.md"
if HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr >/dev/null 2>&1; then
  fail "differing upstream core file must fail Phase 1 without --force-core"
fi
HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr --force-core >/dev/null
grep -q "local-customization (n=3)" "$HOME1/.copilot/agents/tech-lead.agent.md" || fail "--force-core must preserve local/tech-lead.md composition"
HOME="$HOME1" python3 -B "$HOME1/.agents/scripts/sync.py" --home "$HOME1" --only codex,copilot --check >/dev/null || fail "post --force-core --check failed"

# H1 regression: owner overlay symlinked to upstream sources/tech-lead.md must fail Phase 1 even with --force-core
HOME_OV="$SCRATCH/home-ov-trap"
mkdir -p -- "$HOME_OV"
HOME="$HOME_OV" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr >/dev/null
ln -s -- "$HOME_OV/.agents/sources/tech-lead.md" "$HOME_OV/.agents/local/tech-lead.md"
if HOME="$HOME_OV" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr --force-core >/dev/null 2>&1; then
  fail "owner overlay symlinked to sources/tech-lead.md must fail Phase 1 even with --force-core"
fi

# Test 11: Independent target file or $HOME/.agents/agents/tech-lead.md shadow aborts Phase 1 with zero writes
HOME7="$SCRATCH/home7"
mkdir -p -- "$HOME7/.claude/agents"
printf '# hand-written\n' > "$HOME7/.claude/agents/tech-lead.md"
if HOME="$HOME7" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,agy --skip-herdr >/dev/null 2>&1; then
  fail "independent claude tech-lead.md must fail Phase 1"
fi
[[ ! -e "$HOME7/.agents" && ! -e "$HOME7/.gemini" ]] || fail "zero writes allowed after sync preflight conflict"

HOME8="$SCRATCH/home8"
mkdir -p -- "$HOME8/.agents/agents"
printf '# shadow\n' > "$HOME8/.agents/agents/tech-lead.md"
if HOME="$HOME8" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses agy --skip-herdr >/dev/null 2>&1; then
  fail "workspace shadow ~/.agents/agents/tech-lead.md must fail Phase 1"
fi
[[ ! -e "$HOME8/.gemini" ]] || fail "zero writes allowed after agy shadow conflict"

# Test 12: Identical non-0755 sync.py and audit.py (both 0644 and 0700) get exact mode 0755 restored on rerun
for script_rel in scripts/sync.py scripts/audit.py; do
  for bad_mode in 0644 0700; do
    chmod "$bad_mode" "$HOME1/.agents/$script_rel"
    HOME="$HOME1" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot,codex --skip-herdr >/dev/null
    # shellcheck disable=SC2012
    got_mode="$(ls -ld -- "$HOME1/.agents/$script_rel" | awk '{print substr($1, 1, 10)}')"
    [[ "$got_mode" == "-rwxr-xr-x" ]] || fail "expected exact 0755 on $script_rel after chmod $bad_mode, got $got_mode"
  done
done

# Test 13: Custom CODEX_HOME and COPILOT_HOME receive generated Tech Lead configs without touching global instruction files
HOME9="$SCRATCH/home9"
CUSTOM_CODEX="$SCRATCH/custom-codex"
CUSTOM_COPILOT="$SCRATCH/custom-copilot"
mkdir -p -- "$HOME9" "$CUSTOM_CODEX" "$CUSTOM_COPILOT"
HOME="$HOME9" CODEX_HOME="$CUSTOM_CODEX" COPILOT_HOME="$CUSTOM_COPILOT" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex,copilot --skip-herdr >/dev/null
[[ ! -e "$CUSTOM_CODEX/AGENTS.md" && ! -L "$CUSTOM_CODEX/AGENTS.md" ]] || fail "custom CODEX_HOME must not create AGENTS.md"
[[ -f "$CUSTOM_CODEX/tech-lead.config.toml" && ! -L "$CUSTOM_CODEX/tech-lead.config.toml" ]] || fail "custom CODEX_HOME missing generated tech-lead.config.toml"
[[ ! -e "$CUSTOM_COPILOT/copilot-instructions.md" && ! -L "$CUSTOM_COPILOT/copilot-instructions.md" ]] || fail "custom COPILOT_HOME must not create copilot-instructions.md"
[[ -f "$CUSTOM_COPILOT/agents/tech-lead.agent.md" && ! -L "$CUSTOM_COPILOT/agents/tech-lead.agent.md" ]] || fail "custom COPILOT_HOME missing generated tech-lead.agent.md"
[[ ! -e "$HOME9/.codex" && ! -e "$HOME9/.copilot" ]] || fail "default .codex/.copilot must not be created when custom homes are set"

# Test 14: Unwritable (0555) custom CODEX_HOME fails both dry-run and apply in Phase 1 with zero writes (when filesystem enforces 0555)
if [[ "$(id -u)" -ne 0 ]]; then
  HOME10="$SCRATCH/home10"
  RO_CODEX="$SCRATCH/ro-codex"
  mkdir -p -- "$HOME10" "$RO_CODEX"
  chmod 0555 "$RO_CODEX"
  if [[ ! -w "$RO_CODEX" ]]; then
    if HOME="$HOME10" CODEX_HOME="$RO_CODEX" PATH="$TEST_PATH" bash "$INSTALLER" --all-harnesses --skip-herdr --dry-run >/dev/null 2>&1; then
      chmod 0755 "$RO_CODEX"
      fail "dry-run must fail on unwritable 0555 CODEX_HOME"
    fi
    if HOME="$HOME10" CODEX_HOME="$RO_CODEX" PATH="$TEST_PATH" bash "$INSTALLER" --all-harnesses --skip-herdr >/dev/null 2>&1; then
      chmod 0755 "$RO_CODEX"
      fail "apply must fail on unwritable 0555 CODEX_HOME"
    fi
    chmod 0755 "$RO_CODEX"
    [[ -z "$(ls -A "$HOME10")" ]] || fail "zero writes allowed in HOME10 after unwritable CODEX_HOME preflight abort"
  else
    chmod 0755 "$RO_CODEX"
  fi
fi

# Test 15: Planned-path collisions (CODEX_HOME=$HOME/.agents, repeated slash $HOME//.agents, file-as-parent COPILOT_HOME=$HOME/.codex/tech-lead.config.toml) and newline in HOME all fail Phase 1 with zero writes
HOME11="$SCRATCH/home11"
mkdir -p -- "$HOME11"
for bad_codex in "$HOME11/.agents" "$HOME11//.agents"; do
  if HOME="$HOME11" CODEX_HOME="$bad_codex" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr --dry-run >/dev/null 2>&1; then
    fail "dry-run must reject CODEX_HOME=$bad_codex overlapping ~/.agents"
  fi
  if HOME="$HOME11" CODEX_HOME="$bad_codex" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr >/dev/null 2>&1; then
    fail "apply must reject CODEX_HOME=$bad_codex overlapping ~/.agents"
  fi
done
if HOME="$HOME11" COPILOT_HOME="$HOME11/.codex/tech-lead.config.toml" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex,copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject COPILOT_HOME nested under planned Codex tech-lead.config.toml file"
fi
if HOME="$HOME11" COPILOT_HOME="$HOME11/.codex/tech-lead.config.toml" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex,copilot --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject COPILOT_HOME nested under planned Codex tech-lead.config.toml file"
fi
if HOME="$HOME11" CODEX_HOME="$HOME11/.claude/CLAUDE.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject CODEX_HOME overlapping reserved ~/.claude/CLAUDE.md"
fi
if HOME="$HOME11" CODEX_HOME="$HOME11/.claude/CLAUDE.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject CODEX_HOME overlapping reserved ~/.claude/CLAUDE.md"
fi
if HOME="$HOME11" COPILOT_HOME="$SCRATCH/excl-cop-r2" CODEX_HOME="$SCRATCH/excl-cop-r2/copilot-instructions.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject CODEX_HOME overlapping excluded COPILOT_HOME/copilot-instructions.md"
fi
if HOME="$HOME11" COPILOT_HOME="$SCRATCH/excl-cop-r2" CODEX_HOME="$SCRATCH/excl-cop-r2/copilot-instructions.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject CODEX_HOME overlapping excluded COPILOT_HOME/copilot-instructions.md"
fi
if HOME="$HOME11" CODEX_HOME="$SCRATCH/excl-cod-r2" COPILOT_HOME="$SCRATCH/excl-cod-r2/AGENTS.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject COPILOT_HOME overlapping excluded CODEX_HOME/AGENTS.md"
fi
if HOME="$HOME11" CODEX_HOME="$SCRATCH/excl-cod-r2" COPILOT_HOME="$SCRATCH/excl-cod-r2/AGENTS.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject COPILOT_HOME overlapping excluded CODEX_HOME/AGENTS.md"
fi
if HOME="$HOME11" CODEX_HOME="$HOME11/.codex" COPILOT_HOME="$HOME11/.codex/tech-lead.config.toml" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject codex-only output overlapping excluded COPILOT_HOME"
fi
if HOME="$HOME11" CODEX_HOME="$HOME11/.codex" COPILOT_HOME="$HOME11/.codex/tech-lead.config.toml" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject codex-only output overlapping excluded COPILOT_HOME"
fi
if HOME="$HOME11" COPILOT_HOME="$HOME11/.copilot" CODEX_HOME="$HOME11/.copilot/agents/tech-lead.agent.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject copilot-only output overlapping excluded CODEX_HOME"
fi
if HOME="$HOME11" COPILOT_HOME="$HOME11/.copilot" CODEX_HOME="$HOME11/.copilot/agents/tech-lead.agent.md" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses copilot --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject copilot-only output overlapping excluded CODEX_HOME"
fi
if HOME="$HOME11" COPILOT_HOME="$HOME11/.claude" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,copilot --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject COPILOT_HOME=$HOME/.claude colliding with claude/copilot tech-lead definition"
fi
if HOME="$HOME11" COPILOT_HOME="$HOME11/.claude" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude,copilot --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject COPILOT_HOME=$HOME/.claude colliding with claude/copilot tech-lead definition"
fi
if HOME="$HOME11" CODEX_HOME="$HOME11/.claude/skills/dispatch-brief" PATH="$TEST_PATH" bash "$INSTALLER" --all-harnesses --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject CODEX_HOME nested at planned directory symlink"
fi
if HOME="$HOME11" CODEX_HOME="$HOME11/.claude/skills/dispatch-brief" PATH="$TEST_PATH" bash "$INSTALLER" --all-harnesses --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject CODEX_HOME nested at planned directory symlink"
fi
if [[ -d "$(printf '%s' "$HOME11" | tr '[:lower:]' '[:upper:]')" && "$HOME11" -ef "$(printf '%s' "$HOME11" | tr '[:lower:]' '[:upper:]')" ]]; then
  if HOME="$HOME11" CODEX_HOME="$HOME11/.Agents" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr --dry-run >/dev/null 2>&1; then
    fail "dry-run must reject case-alias CODEX_HOME=$HOME11/.Agents on case-insensitive volume"
  fi
  if HOME="$HOME11" CODEX_HOME="$HOME11/.Agents" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr >/dev/null 2>&1; then
    fail "apply must reject case-alias CODEX_HOME=$HOME11/.Agents on case-insensitive volume"
  fi
fi
[[ -z "$(ls -A "$HOME11")" ]] || fail "zero writes allowed in HOME11 after planned-path collision aborts"

NL_HOME="$SCRATCH/home"$'\n'"line"
if HOME="$NL_HOME" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "HOME containing newline must be rejected"
fi

# R2-M14 regression: owner overlay backed by an existing regular file under preserved local/runs must NOT be rejected
mkdir -p -- "$HOME_OV/.agents/local/runs/notes"
printf '# Valid overlay\n' > "$HOME_OV/.agents/local/runs/notes/tech-lead-src.md"
rm -f -- "$HOME_OV/.agents/local/tech-lead.md"
ln -s -- "$HOME_OV/.agents/local/runs/notes/tech-lead-src.md" "$HOME_OV/.agents/local/tech-lead.md"
HOME="$HOME_OV" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex --skip-herdr --dry-run >/dev/null || fail "overlay backed by existing file under preserved local/runs must pass dry-run"

# Test 16: Printed sync and audit follow-up commands preserve literal '$' and live HERDR_APP_HOME context (R2-H3)
HOME12="$SCRATCH/home12"
LIT_CODEX="$SCRATCH/codex-\$R3_LITERAL_NAME"
CUSTOM_HERDR_APP="$SCRATCH/herdr-app-\$R3_LITERAL_NAME"
mkdir -p -- "$HOME12" "$LIT_CODEX" "$CUSTOM_HERDR_APP"
printf '{"programs":{"bad":{"run":["copilot","--allow-tool=shell(hc send:*)"]}}}\n' > "$CUSTOM_HERDR_APP/programs.json"
out16="$(HOME="$HOME12" CODEX_HOME="$LIT_CODEX" HERDR_APP_HOME="$CUSTOM_HERDR_APP" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses codex)"
followup16="$(printf '%s\n' "$out16" | sed -n 's/^.*then run: //p' | head -n 1)"
audit16="$(printf '%s\n' "$out16" | sed -n 's/^.*Verify convergence with: //p' | head -n 1)"
[[ -n "$followup16" ]] || fail "missing sync follow-up command in Test 16 output"
[[ -n "$audit16" ]] || fail "missing audit follow-up command in Test 16 output"
printf '%s\n' "$out16" | grep -Fq "$CUSTOM_HERDR_APP/programs.json" || fail "setup text must reference effective HERDR_APP_HOME/programs.json"
R3_LITERAL_NAME="expanded" PATH="$TEST_PATH" bash -c "$followup16 --check" >/dev/null || fail "printed sync command failed literal \$ check: $followup16"
cat > "$HOME12/.agents/local/tech-lead.md" <<'EOF'
# Machine-Local Tech Lead Bindings

## Active Matrix

- **Primary Tech Lead**: `codex` · `test-model`

| Agent · model | Use | Status | n | Basis |
| --- | --- | --- | --- | --- |
| `codex` · `test-model` (`high`) | Tech Lead carrier | `assigned` | 0 | Test |
EOF
R3_LITERAL_NAME="expanded" PATH="$TEST_PATH" bash -c "$followup16" >/dev/null || fail "printed sync apply failed: $followup16"
if R3_LITERAL_NAME="expanded" PATH="$TEST_PATH" bash -c "$audit16" >/dev/null 2>&1; then
  fail "printed audit --strict command must fail on wildcard grant in redirected HERDR_APP_HOME"
fi
printf '{"programs":{"ok":{"run":["codex","--no-daemon","-p","tech-lead"]}}}\n' > "$CUSTOM_HERDR_APP/programs.json"
R3_LITERAL_NAME="expanded" PATH="$TEST_PATH" bash -c "$audit16" >/dev/null || fail "printed audit --strict command failed after fixing HERDR_APP_HOME: $audit16"

# Test 17: Harness skill symlink pointing to a wrong sibling directory fails preflight in both dry-run and apply
mkdir -p -- "$SCRATCH/decoy-dispatch-brief"
cp -- "$HOME2/.agents/skills/dispatch-brief/SKILL.md" "$SCRATCH/decoy-dispatch-brief/SKILL.md"
rm -f -- "$HOME2/.claude/skills/dispatch-brief"
ln -s -- "$SCRATCH/decoy-dispatch-brief" "$HOME2/.claude/skills/dispatch-brief"
if HOME="$HOME2" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude --skip-herdr --dry-run >/dev/null 2>&1; then
  fail "dry-run must reject harness skill symlink pointing to a different directory"
fi
if HOME="$HOME2" PATH="$TEST_PATH" bash "$INSTALLER" --harnesses claude --skip-herdr >/dev/null 2>&1; then
  fail "apply must reject harness skill symlink pointing to a different directory"
fi

# Test 18: Partial Herdr (hc-only without herdr-app) defaults cleanly to direct CLI (--skip-herdr) even with a stale wildcard template
HOME13="$SCRATCH/home13"
HC_ONLY_BIN="$SCRATCH/hc-only-bin"
mkdir -p -- "$HOME13/.config/herdr-core/templates" "$HC_ONLY_BIN"
cp -- "$FAKE_BIN/claude" "$FAKE_BIN/hc" "$HC_ONLY_BIN/"
chmod +x "$HC_ONLY_BIN"/*
cat > "$HOME13/.config/herdr-core/templates/stale.md" <<'EOF'
---
name: stale
description: old
command: copilot --allow-tool="shell(hc send:*)"
---
EOF
out18="$(HOME="$HOME13" PATH="$HC_ONLY_BIN:$MIN_BIN" bash "$INSTALLER" --harnesses claude)"
[[ ! -e "$HOME13/.agents/skills/hc" && ! -L "$HOME13/.claude/skills/hc" ]] || fail "hc-only install must not generate or link hc skill"
audit18="$(printf '%s\n' "$out18" | sed -n 's/^.*Verify convergence with: //p' | head -n 1)"
[[ -n "$audit18" && "$audit18" == *"--skip-herdr"* ]] || fail "hc-only extracted follow-up audit command must contain --skip-herdr: $audit18"
cat > "$HOME13/.agents/local/tech-lead.md" <<'EOF'
# Machine-Local Tech Lead Bindings

## Active Matrix

- **Primary Tech Lead**: `claude` · `test-model`

| Agent · model | Use | Status | n | Basis |
| --- | --- | --- | --- | --- |
| `claude` · `test-model` (`high`) | Tech Lead carrier | `assigned` | 0 | Test |
EOF
HOME="$HOME13" python3 -B "$HOME13/.agents/scripts/sync.py" --home "$HOME13" --only claude >/dev/null
HOME="$HOME13" PATH="$HC_ONLY_BIN:$MIN_BIN" python3 -B "$REPO_ROOT/core/scripts/audit.py" --repo "$REPO_ROOT" --home "$HOME13" --harnesses claude --strict >/dev/null || fail "hc-only strict audit must pass without Herdr conflict"

echo "BASH INSTALLER TESTS OK (18/18 passed)"
