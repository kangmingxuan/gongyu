#!/usr/bin/env bash
set -euo pipefail

# Two-phase (preflight -> apply) idempotent installer for Gongyu's portable
# ~/.agents multi-agent orchestration core on macOS and Linux.
#
# Safety guarantees:
# - Validates $HOME (absolute, ordinary existing directory) and ALL destinations
#   and ancestor directories under $HOME before writing a single byte (identical
#   checks in --dry-run and real apply; --dry-run writes zero files to disk).
# - Rejects symlinks or non-directory entries at ancestor directories (including
#   pre-existing Herdr skill directories) and rejects symlinks or non-regular
#   entries at core file destinations, generated SKILL.md targets,
#   ~/.agents/local/dispatch-log.md, and ~/.claude/CLAUDE.md, even when
#   --force-core is passed.
# - Checks nearest existing writable ancestor directories during preflight
#   (concurrent state changes or exotic ACLs can still surface during apply).
# - Never overwrites an existing ~/.agents/local/dispatch-log.md or differing
#   generated skill manual without explicit resolution (or --force-core on regular
#   files only).

DRY_RUN=0
FORCE_CORE=0
SKIP_SKILLS_GEN=0
SKIP_HERDR=0
ALL_HARNESSES=0
FILTER_HARNESSES=0
RAW_HARNESSES=()

usage() {
  cat <<'EOF'
Usage: install.sh [--dry-run] [--force-core] [--skip-skills-gen] [--skip-herdr]
                  [--all-harnesses | --harnesses <list>]

Options:
  --dry-run            Run full preflight conflict checks and print planned actions with zero disk writes.
  --force-core         Allow overwriting differing REGULAR core files and REGULAR generated Herdr
                       SKILL.md files under ~/.agents/ (never touches ~/.agents/local/ and never
                       follows destination symlinks).
  --skip-skills-gen    Skip generating ~/.agents/skills/{hc,herdr-app}/SKILL.md from local binaries
                       (existing regular manuals are still linked unless --skip-herdr is also passed).
  --skip-herdr         Exclude Herdr completely: skip hc/herdr-app binary lookups, manual generation,
                       skill links, missing-manual warnings, and Herdr next-step hints.
  --all-harnesses      Create symlinks for all four harnesses (copilot, codex, claude, agy) even if
                       a CLI is not currently found on PATH. Cannot combine with --harnesses.
  --harnesses <list>   Comma-separated subset of harnesses (copilot, codex, claude, agy); may be
                       repeated. Unselected harnesses are skipped without checking or modifying their
                       directories. Fails preflight if any selected harness is missing on PATH.
  -h, --help           Show this help text.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --force-core) FORCE_CORE=1 ;;
    --skip-skills-gen) SKIP_SKILLS_GEN=1 ;;
    --skip-herdr) SKIP_HERDR=1 ;;
    --all-harnesses) ALL_HARNESSES=1 ;;
    --harnesses)
      if [[ $# -lt 2 ]]; then
        echo "ERROR: --harnesses requires an argument." >&2
        exit 2
      fi
      FILTER_HARNESSES=1
      RAW_HARNESSES+=("$2")
      shift
      ;;
    --harnesses=*)
      FILTER_HARNESSES=1
      RAW_HARNESSES+=("${1#*=}")
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

if [[ "$FILTER_HARNESSES" -eq 1 && "$ALL_HARNESSES" -eq 1 ]]; then
  echo "ERROR: Cannot combine --harnesses with --all-harnesses." >&2
  exit 2
fi

if [[ -z "${HOME:-}" || "$HOME" != /* ]]; then
  echo "ERROR: HOME must be a non-empty absolute path (got '${HOME:-}')." >&2
  exit 1
fi
# Walk every ancestor segment of HOME (rejecting '.', '..', symlinks, and non-directories; safe with spaces/globs)
_home_cur=""
_home_rest="${HOME#/}"
while [[ -n "$_home_rest" ]]; do
  if [[ "$_home_rest" == */* ]]; then
    _home_seg="${_home_rest%%/*}"
    _home_rest="${_home_rest#*/}"
  else
    _home_seg="$_home_rest"
    _home_rest=""
  fi
  [[ -z "$_home_seg" ]] && continue
  if [[ "$_home_seg" == "." || "$_home_seg" == ".." ]]; then
    echo "ERROR: HOME must not contain relative path segments ('.' or '..'): $HOME" >&2
    exit 1
  fi
  _home_cur="${_home_cur}/${_home_seg}"
  if [[ -L "$_home_cur" || ! -d "$_home_cur" ]]; then
    echo "ERROR: HOME or an ancestor directory is a symlink or missing/non-directory: $_home_cur" >&2
    exit 1
  fi
done
if [[ -z "$_home_cur" ]]; then
  echo "ERROR: Refusing to install into filesystem root '/'." >&2
  exit 1
fi
HOME="$(CDPATH='' cd -P -- "$_home_cur" && pwd -P)"
if [[ -z "$HOME" || "$HOME" == "/" ]]; then
  echo "ERROR: Refusing to install into filesystem root '/'." >&2
  exit 1
fi

SEL_COPILOT=0; SEL_CODEX=0; SEL_CLAUDE=0; SEL_AGY=0
if [[ "$FILTER_HARNESSES" -eq 1 ]]; then
  sel_count=0
  for raw_entry in "${RAW_HARNESSES[@]}"; do
    if [[ -z "$raw_entry" ]]; then
      echo "ERROR: Invalid empty harness entry in --harnesses." >&2
      exit 2
    fi
    rest="$raw_entry"
    while true; do
      if [[ "$rest" == *,* ]]; then
        tok="${rest%%,*}"
        rest="${rest#*,}"
        has_more=1
      else
        tok="$rest"
        has_more=0
      fi
      norm="${tok#"${tok%%[![:space:]]*}"}"
      norm="${norm%"${norm##*[![:space:]]}"}"
      norm="$(printf '%s' "$norm" | tr '[:upper:]' '[:lower:]')"
      if [[ -z "$norm" ]]; then
        echo "ERROR: Invalid empty harness token in --harnesses ('$raw_entry'). Allowed values: copilot, codex, claude, agy." >&2
        exit 2
      fi
      case "$norm" in
        copilot) SEL_COPILOT=1 ;;
        codex) SEL_CODEX=1 ;;
        claude) SEL_CLAUDE=1 ;;
        agy) SEL_AGY=1 ;;
        *)
          echo "ERROR: Unknown harness '$tok' in --harnesses. Allowed values: copilot, codex, claude, agy." >&2
          exit 2
          ;;
      esac
      sel_count=$((sel_count + 1))
      [[ "$has_more" -eq 0 ]] && break
    done
  done
  if [[ "$sel_count" -eq 0 ]]; then
    echo "ERROR: At least one harness must be specified with --harnesses." >&2
    exit 2
  fi
fi

SCRIPT_DIR="$(CDPATH='' cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(CDPATH='' cd -P -- "$SCRIPT_DIR/.." && pwd -P)"
CORE_SRC="$REPO_ROOT/core"
AGENTS_HOME="$HOME/.agents"

if [[ ! -d "$CORE_SRC" ]]; then
  echo "ERROR: Missing core directory at $CORE_SRC" >&2
  exit 1
fi

CONFLICTS=0
SEEN_BAD_ANCESTORS="|"
SEEN_UNWRITABLE_PARENTS="|"

record_conflict() {
  printf '[conflict] %s\n' "$1" >&2
  CONFLICTS=$((CONFLICTS + 1))
}

log_action() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] %s\n' "$1"
  else
    printf '[apply]   %s\n' "$1"
  fi
}

# Verify no existing parent directory component under $HOME up to $rel is a symlink
# or non-directory, and check that the nearest existing ancestor is writable when
# requested ($2 = "writable"). Sets ANCESTORS_OK=1 or 0.
ANCESTORS_OK=1
check_home_ancestors() {
  local rel="$1"
  local need_writable="${2:-}"
  local dir_part
  dir_part="$(dirname -- "$rel")"
  ANCESTORS_OK=1
  local cur="$HOME"
  local nearest_existing="$HOME"
  if [[ "$dir_part" != "." && -n "$dir_part" ]]; then
    local IFS='/'
    local seg
    for seg in $dir_part; do
      [[ -z "$seg" ]] && continue
      cur="$cur/$seg"
      if [[ -L "$cur" || ( -e "$cur" && ! -d "$cur" ) ]]; then
        ANCESTORS_OK=0
        if [[ "$SEEN_BAD_ANCESTORS" != *"|$cur|"* ]]; then
          SEEN_BAD_ANCESTORS="${SEEN_BAD_ANCESTORS}${cur}|"
          record_conflict "Unsafe parent directory under HOME (symlink or non-directory): $cur"
        fi
        return 0
      fi
      if [[ -d "$cur" ]]; then
        nearest_existing="$cur"
      fi
    done
  fi
  if [[ "$need_writable" == "writable" && ( ! -w "$nearest_existing" || ! -x "$nearest_existing" ) ]]; then
    ANCESTORS_OK=0
    if [[ "$SEEN_UNWRITABLE_PARENTS" != *"|$nearest_existing|"* ]]; then
      SEEN_UNWRITABLE_PARENTS="${SEEN_UNWRITABLE_PARENTS}${nearest_existing}|"
      record_conflict "Parent directory is not writable and searchable (need +wx): $nearest_existing"
    fi
  fi
  return 0
}

resolve_harness() {
  local name="$1"
  local selected="$2"
  local installed=0
  if type -P "$name" >/dev/null 2>&1; then
    installed=1
  fi
  if [[ "$FILTER_HARNESSES" -eq 1 ]]; then
    if [[ "$selected" -eq 0 ]]; then
      RESOLVED_ENABLED=0
      RESOLVED_REASON="not-selected"
      return 0
    fi
    if [[ "$installed" -eq 0 ]]; then
      record_conflict "Requested harness '$name' was not found on PATH; install it first or omit it from --harnesses."
      RESOLVED_ENABLED=0
      RESOLVED_REASON="missing-selected"
      return 0
    fi
    RESOLVED_ENABLED=1
    RESOLVED_REASON="selected"
    return 0
  fi
  if [[ "$ALL_HARNESSES" -eq 1 || "$installed" -eq 1 ]]; then
    RESOLVED_ENABLED=1
    RESOLVED_REASON="auto"
    return 0
  fi
  RESOLVED_ENABLED=0
  RESOLVED_REASON="not-installed"
}

CORE_FILES=(
  "AGENTS.md"
  "agents/tech-lead.md"
  "skills/dispatch-brief/SKILL.md"
  "skills/maintain-local-ai-tools/SKILL.md"
)
if [[ -f "$CORE_SRC/skills/maintain-local-ai-tools/agents/openai.yaml" ]]; then
  CORE_FILES+=("skills/maintain-local-ai-tools/agents/openai.yaml")
fi

# Keep generated Herdr skill candidates in memory so --dry-run writes zero bytes to disk.
HC_CANDIDATE_READY=0
HC_CANDIDATE_CONTENT=""
HERDR_APP_CANDIDATE_READY=0
HERDR_APP_CANDIDATE_CONTENT=""

if [[ "$SKIP_HERDR" -eq 1 ]]; then
  printf '[skip]    Herdr excluded by --skip-herdr; skipping hc and herdr-app manual generation and skill links.\n'
elif [[ "$SKIP_SKILLS_GEN" -eq 0 ]]; then
  for pair in \
    "hc|Run, inspect, steer, and clean up persistent worker terminals." \
    "herdr-app|Inspect and arrange spaces, tabs, and panes in the Herdr window."
  do
    tool="${pair%%|*}"
    desc="${pair#*|}"
    if ! type -P "$tool" >/dev/null 2>&1; then
      printf '[warn]    %s not found on PATH; skipping %s/skills/%s/SKILL.md generation.\n' "$tool" "$AGENTS_HOME" "$tool"
      continue
    fi
    manual=""
    if ! manual="$("$tool" --skill)"; then
      record_conflict "'$tool --skill' exited non-zero."
      continue
    fi
    trimmed="${manual#"${manual%%[![:space:]]*}"}"
    if [[ "$trimmed" != "# "* ]]; then
      record_conflict "Unexpected output from '$tool --skill' (expected Markdown '# ' heading)."
      continue
    fi
    built="$(printf '%s\nname: %s\ndescription: %s\n%s\n%s\n' '---' "$tool" "$desc" '---' "$trimmed")"
    if [[ "$tool" == "hc" ]]; then
      HC_CANDIDATE_READY=1
      HC_CANDIDATE_CONTENT="$built"
    else
      HERDR_APP_CANDIDATE_READY=1
      HERDR_APP_CANDIDATE_CONTENT="$built"
    fi
  done
fi

skill_manual_ready() {
  local skill="$1"
  local rel="skills/$skill/SKILL.md"
  local live_file="$AGENTS_HOME/$rel"
  if [[ "$skill" == "hc" && "$HC_CANDIDATE_READY" -eq 1 ]]; then
    return 0
  fi
  if [[ "$skill" == "herdr-app" && "$HERDR_APP_CANDIDATE_READY" -eq 1 ]]; then
    return 0
  fi
  # Validate all ancestor directories under HOME before trusting an existing manual
  check_home_ancestors ".agents/$rel"
  if [[ "$ANCESTORS_OK" -eq 0 ]]; then
    return 1
  fi
  if [[ -f "$live_file" && ! -L "$live_file" ]]; then
    return 0
  fi
  return 1
}

check_core_target() {
  local rel="$1"
  local src="$CORE_SRC/$rel"
  local dst="$AGENTS_HOME/$rel"
  if [[ ! -f "$src" || -L "$src" ]]; then
    record_conflict "Missing or invalid source file in repo: $src"
    return 0
  fi
  local need_w="writable"
  if [[ -f "$dst" && ! -L "$dst" ]]; then
    if cmp -s -- "$src" "$dst" || [[ "$FORCE_CORE" -eq 0 ]]; then
      need_w=""
    fi
  fi
  check_home_ancestors ".agents/$rel" "$need_w"
  [[ "$ANCESTORS_OK" -eq 0 ]] && return 0
  if [[ -L "$dst" ]]; then
    record_conflict "Destination is a symlink (refusing to follow even with --force-core): $dst"
  elif [[ -e "$dst" && ! -f "$dst" ]]; then
    record_conflict "Destination exists and is not a regular file: $dst"
  elif [[ -f "$dst" && ! -r "$dst" ]]; then
    record_conflict "Destination is not readable: $dst"
  fi
}

check_generated_skill_target() {
  local tool="$1"
  local ready="$2"
  local content="$3"
  [[ "$ready" -eq 0 ]] && return 0
  local rel="skills/$tool/SKILL.md"
  local dst="$AGENTS_HOME/$rel"
  local need_w="writable"
  if [[ -f "$dst" && ! -L "$dst" ]] && printf '%s\n' "$content" | cmp -s -- - "$dst"; then
    need_w=""
  fi
  check_home_ancestors ".agents/$rel" "$need_w"
  [[ "$ANCESTORS_OK" -eq 0 ]] && return 0
  if [[ -L "$dst" ]]; then
    record_conflict "Generated skill destination is a symlink (refusing to overwrite): $dst"
  elif [[ -e "$dst" && ! -f "$dst" ]]; then
    record_conflict "Generated skill destination exists and is not a regular file: $dst"
  elif [[ -f "$dst" ]]; then
    if [[ ! -r "$dst" ]]; then
      record_conflict "Generated skill destination is not readable: $dst"
    elif ! printf '%s\n' "$content" | cmp -s -- - "$dst"; then
      if [[ "$FORCE_CORE" -eq 0 ]]; then
        record_conflict "Existing $dst differs from '$tool --skill' (review/back up or re-run with --force-core, or pass --skip-skills-gen)."
      fi
    fi
  fi
}

check_symlink_target() {
  local src="$1"
  local rel_dst="$2"
  local expected_kind="$3" # file or dir
  local dst="$HOME/$rel_dst"
  local need_w="writable"
  if [[ -L "$dst" ]]; then
    local kind_ok=0
    if [[ "$expected_kind" == "dir" && -d "$dst" ]]; then
      kind_ok=1
    elif [[ "$expected_kind" == "file" && -f "$dst" ]]; then
      kind_ok=1
    fi
    if [[ "$kind_ok" -eq 1 && -e "$src" && "$src" -ef "$dst" ]]; then
      need_w=""
    fi
  fi
  check_home_ancestors "$rel_dst" "$need_w"
  [[ "$ANCESTORS_OK" -eq 0 ]] && return 0
  if [[ -L "$dst" ]]; then
    local kind_ok=0
    if [[ "$expected_kind" == "dir" && -d "$dst" ]]; then
      kind_ok=1
    elif [[ "$expected_kind" == "file" && -f "$dst" ]]; then
      kind_ok=1
    fi
    if [[ "$kind_ok" -eq 1 && -e "$src" && "$src" -ef "$dst" ]]; then
      return 0
    fi
    record_conflict "Existing symlink conflict at $dst (points elsewhere, wrong type, or broken; review manually)."
  elif [[ -e "$dst" ]]; then
    record_conflict "Existing non-symlink file/directory at $dst (back up or merge manually before running)."
  fi
}

CLAUDE_MD="$HOME/.claude/CLAUDE.md"
CLAUDE_ACTION="none"
CLAUDE_HAS_BOM=0
CLAUDE_USE_CRLF=0

check_claude_import() {
  check_home_ancestors ".claude/CLAUDE.md"
  [[ "$ANCESTORS_OK" -eq 0 ]] && return 0
  if [[ -L "$CLAUDE_MD" ]]; then
    record_conflict "$CLAUDE_MD is a symlink (update its source of truth manually to include '@~/.agents/AGENTS.md')."
    return 0
  elif [[ -e "$CLAUDE_MD" && ! -f "$CLAUDE_MD" ]]; then
    record_conflict "$CLAUDE_MD exists and is not a regular file."
    return 0
  elif [[ -f "$CLAUDE_MD" ]]; then
    if [[ ! -r "$CLAUDE_MD" ]]; then
      record_conflict "$CLAUDE_MD is not readable."
      return 0
    fi
    if ! command -v python3 >/dev/null 2>&1; then
      record_conflict "python3 is required to strictly validate UTF-8 encoding of existing $CLAUDE_MD (install python3 or add '@~/.agents/AGENTS.md' manually)."
      return 0
    fi
    local inspect_out=""
    local inspect_rc=0
    inspect_out="$(python3 - "$CLAUDE_MD" <<'PY' 2>&1
import pathlib, re, sys
p = pathlib.Path(sys.argv[1])
raw = p.read_bytes()
if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
    sys.exit('UTF-16 BOM detected')
if b'\x00' in raw:
    sys.exit('NUL byte detected')
has_bom = raw.startswith(b'\xef\xbb\xbf')
body = raw[3:] if has_bom else raw
try:
    text = body.decode('utf-8')
except UnicodeDecodeError as e:
    sys.exit(f'invalid UTF-8: {e}')
# Match lines strictly on LF or CRLF (case-sensitive exact line match, parity with install.ps1)
lines = re.split(r'\r?\n', text)
if '@~/.agents/AGENTS.md' in lines:
    print('ok')
else:
    eol = 'crlf' if '\r\n' in text else 'lf'
    print(f'prepend:{int(has_bom)}:{eol}')
PY
)" || inspect_rc=$?
    if [[ "$inspect_rc" -ne 0 ]]; then
      record_conflict "Cannot safely inspect $CLAUDE_MD ($inspect_out). Update it manually to preserve its original encoding."
      return 0
    fi
    case "$inspect_out" in
      ok)
        CLAUDE_ACTION="ok"
        ;;
      prepend:0:lf|prepend:0:crlf|prepend:1:lf|prepend:1:crlf)
        check_home_ancestors ".claude/CLAUDE.md" "writable"
        [[ "$ANCESTORS_OK" -eq 0 ]] && return 0
        [[ ! -w "$CLAUDE_MD" ]] && { record_conflict "$CLAUDE_MD is not writable; cannot prepend '@~/.agents/AGENTS.md'."; return 0; }
        CLAUDE_ACTION="prepend"
        [[ "$inspect_out" == prepend:1:* ]] && CLAUDE_HAS_BOM=1 || CLAUDE_HAS_BOM=0
        [[ "$inspect_out" == *:crlf ]] && CLAUDE_USE_CRLF=1 || CLAUDE_USE_CRLF=0
        ;;
      *)
        record_conflict "Unexpected inspection result for $CLAUDE_MD: $inspect_out"
        ;;
    esac
  else
    check_home_ancestors ".claude/CLAUDE.md" "writable"
    [[ "$ANCESTORS_OK" -eq 0 ]] && return 0
    CLAUDE_ACTION="create"
  fi
}

echo "=== Phase 1: Preflight checks ==="
for rel in "${CORE_FILES[@]}"; do
  check_core_target "$rel"
done

local_runs_need_w=""
[[ ! -d "$AGENTS_HOME/local/runs" ]] && local_runs_need_w="writable"
check_home_ancestors ".agents/local/runs/placeholder" "$local_runs_need_w"
if [[ "$ANCESTORS_OK" -eq 1 ]]; then
  if [[ -L "$AGENTS_HOME/local/runs" || ( -e "$AGENTS_HOME/local/runs" && ! -d "$AGENTS_HOME/local/runs" ) ]]; then
    record_conflict "Invalid ~/.agents/local/runs (symlink or non-directory): $AGENTS_HOME/local/runs"
  fi
fi

local_log_need_w=""
[[ ! -f "$AGENTS_HOME/local/dispatch-log.md" ]] && local_log_need_w="writable"
check_home_ancestors ".agents/local/dispatch-log.md" "$local_log_need_w"
if [[ "$ANCESTORS_OK" -eq 1 ]]; then
  if [[ -L "$AGENTS_HOME/local/dispatch-log.md" ]]; then
    record_conflict "Refusing to touch symlink at $AGENTS_HOME/local/dispatch-log.md (including dangling links)."
  elif [[ -e "$AGENTS_HOME/local/dispatch-log.md" && ! -f "$AGENTS_HOME/local/dispatch-log.md" ]]; then
    record_conflict "Non-regular file at $AGENTS_HOME/local/dispatch-log.md."
  fi
fi

check_generated_skill_target "hc" "$HC_CANDIDATE_READY" "$HC_CANDIDATE_CONTENT"
check_generated_skill_target "herdr-app" "$HERDR_APP_CANDIDATE_READY" "$HERDR_APP_CANDIDATE_CONTENT"

RESOLVED_ENABLED=0; RESOLVED_REASON=""
resolve_harness "copilot" "$SEL_COPILOT"; HAS_COPILOT="$RESOLVED_ENABLED"; REASON_COPILOT="$RESOLVED_REASON"
resolve_harness "codex"   "$SEL_CODEX";   HAS_CODEX="$RESOLVED_ENABLED";   REASON_CODEX="$RESOLVED_REASON"
resolve_harness "claude"  "$SEL_CLAUDE";  HAS_CLAUDE="$RESOLVED_ENABLED";  REASON_CLAUDE="$RESOLVED_REASON"
resolve_harness "agy"     "$SEL_AGY";     HAS_AGY="$RESOLVED_ENABLED";     REASON_AGY="$RESOLVED_REASON"

if [[ "$SKIP_HERDR" -eq 1 ]]; then
  SKILL_NAMES=("dispatch-brief" "maintain-local-ai-tools")
else
  SKILL_NAMES=("dispatch-brief" "hc" "herdr-app" "maintain-local-ai-tools")
fi

if [[ "$HAS_COPILOT" -eq 1 ]]; then
  check_symlink_target "$AGENTS_HOME/AGENTS.md" ".copilot/copilot-instructions.md" "file"
  check_symlink_target "$AGENTS_HOME/agents/tech-lead.md" ".copilot/agents/tech-lead.agent.md" "file"
elif [[ "$REASON_COPILOT" == "not-selected" ]]; then
  printf '[skip]    copilot excluded by --harnesses; skipping ~/.copilot links.\n'
elif [[ "$REASON_COPILOT" == "not-installed" ]]; then
  printf '[skip]    copilot CLI not found on PATH; skipping ~/.copilot links (install copilot and re-run, or pass --all-harnesses).\n'
fi

if [[ "$HAS_CODEX" -eq 1 ]]; then
  check_symlink_target "$AGENTS_HOME/AGENTS.md" ".codex/AGENTS.md" "file"
elif [[ "$REASON_CODEX" == "not-selected" ]]; then
  printf '[skip]    codex excluded by --harnesses; skipping ~/.codex links.\n'
elif [[ "$REASON_CODEX" == "not-installed" ]]; then
  printf '[skip]    codex CLI not found on PATH; skipping ~/.codex links (install codex and re-run, or pass --all-harnesses).\n'
fi

if [[ "$HAS_AGY" -eq 1 ]]; then
  check_symlink_target "$AGENTS_HOME/AGENTS.md" ".gemini/AGENTS.md" "file"
  check_symlink_target "$AGENTS_HOME/agents/tech-lead.md" ".gemini/config/agents/tech-lead/agent.md" "file"
  for skill in "${SKILL_NAMES[@]}"; do
    if [[ "$skill" == "hc" || "$skill" == "herdr-app" ]]; then
      if ! skill_manual_ready "$skill"; then
        continue
      fi
    fi
    check_symlink_target "$AGENTS_HOME/skills/$skill" ".gemini/config/skills/$skill" "dir"
  done
elif [[ "$REASON_AGY" == "not-selected" ]]; then
  printf '[skip]    agy excluded by --harnesses; skipping ~/.gemini links.\n'
elif [[ "$REASON_AGY" == "not-installed" ]]; then
  printf '[skip]    agy CLI not found on PATH; skipping ~/.gemini links (install agy and re-run, or pass --all-harnesses).\n'
fi

if [[ "$HAS_CLAUDE" -eq 1 ]]; then
  check_symlink_target "$AGENTS_HOME/agents/tech-lead.md" ".claude/agents/tech-lead.md" "file"
  for skill in "${SKILL_NAMES[@]}"; do
    if [[ "$skill" == "hc" || "$skill" == "herdr-app" ]]; then
      if ! skill_manual_ready "$skill"; then
        continue
      fi
    fi
    check_symlink_target "$AGENTS_HOME/skills/$skill" ".claude/skills/$skill" "dir"
  done
  check_claude_import
elif [[ "$REASON_CLAUDE" == "not-selected" ]]; then
  printf '[skip]    claude excluded by --harnesses; skipping ~/.claude links and CLAUDE.md import.\n'
elif [[ "$REASON_CLAUDE" == "not-installed" ]]; then
  printf '[skip]    claude CLI not found on PATH; skipping ~/.claude links and CLAUDE.md import (install claude and re-run, or pass --all-harnesses).\n'
fi

if [[ "$CONFLICTS" -gt 0 ]]; then
  echo "ABORTED: $CONFLICTS preflight conflict(s) detected. Zero files were modified." >&2
  exit 1
fi
echo "[ok]      Preflight passed with 0 conflicts."

echo "=== Phase 2: Core files, local state, manuals, and links ==="
for rel in "${CORE_FILES[@]}"; do
  src="$CORE_SRC/$rel"
  dst="$AGENTS_HOME/$rel"
  if [[ -f "$dst" ]]; then
    if cmp -s -- "$src" "$dst"; then
      printf '[ok]      %s (already matches)\n' "$dst"
      continue
    fi
    if [[ "$FORCE_CORE" -eq 0 ]]; then
      printf '[skip]    %s already exists and differs (re-run with --force-core to replace, or merge manually)\n' "$dst"
      continue
    fi
    log_action "Overwrite regular file $dst from repo"
  else
    log_action "Install $dst from repo"
  fi
  if [[ "$DRY_RUN" -eq 0 ]]; then
    mkdir -p -- "$(dirname -- "$dst")"
    tmp="$(mktemp "$(dirname -- "$dst")/.install.XXXXXX")"
    cp -- "$src" "$tmp"
    mv -f -- "$tmp" "$dst"
  fi
done

if [[ ! -d "$AGENTS_HOME/local/runs" ]]; then
  log_action "Create $AGENTS_HOME/local/runs"
  [[ "$DRY_RUN" -eq 0 ]] && mkdir -p -- "$AGENTS_HOME/local/runs"
else
  printf '[ok]      %s exists\n' "$AGENTS_HOME/local/runs"
fi

if [[ ! -f "$AGENTS_HOME/local/dispatch-log.md" ]]; then
  log_action "Create empty $AGENTS_HOME/local/dispatch-log.md"
  if [[ "$DRY_RUN" -eq 0 ]]; then
    mkdir -p -- "$AGENTS_HOME/local"
    (
      set -C
      cat > "$AGENTS_HOME/local/dispatch-log.md" <<'EOF'
# Local Dispatch Log

Append dated dispatch records, Shadow Trials, and Tech Lead self-audits here.
EOF
    )
  fi
else
  printf '[ok]      %s preserved\n' "$AGENTS_HOME/local/dispatch-log.md"
fi

apply_generated_skill() {
  local tool="$1"
  local ready="$2"
  local content="$3"
  [[ "$ready" -eq 0 ]] && return 0
  local dst="$AGENTS_HOME/skills/$tool/SKILL.md"
  if [[ -f "$dst" ]] && printf '%s\n' "$content" | cmp -s -- - "$dst"; then
    printf '[ok]      %s (already matches '\''%s --skill'\'')\n' "$dst" "$tool"
  else
    log_action "Write $dst from '$tool --skill'"
    if [[ "$DRY_RUN" -eq 0 ]]; then
      mkdir -p -- "$(dirname -- "$dst")"
      tmp="$(mktemp "$(dirname -- "$dst")/.skill.XXXXXX")"
      printf '%s\n' "$content" > "$tmp"
      mv -f -- "$tmp" "$dst"
    fi
  fi
}

apply_generated_skill "hc" "$HC_CANDIDATE_READY" "$HC_CANDIDATE_CONTENT"
apply_generated_skill "herdr-app" "$HERDR_APP_CANDIDATE_READY" "$HERDR_APP_CANDIDATE_CONTENT"

apply_symlink() {
  local src="$1"
  local rel_dst="$2"
  local dst="$HOME/$rel_dst"
  if [[ -L "$dst" && -e "$dst" && -e "$src" && "$src" -ef "$dst" ]]; then
    printf '[ok]      %s -> %s\n' "$dst" "$src"
    return 0
  fi
  log_action "Link $dst -> $src"
  if [[ "$DRY_RUN" -eq 0 ]]; then
    mkdir -p -- "$(dirname -- "$dst")"
    ln -s -- "$src" "$dst"
  fi
}

if [[ "$HAS_COPILOT" -eq 1 ]]; then
  apply_symlink "$AGENTS_HOME/AGENTS.md" ".copilot/copilot-instructions.md"
  apply_symlink "$AGENTS_HOME/agents/tech-lead.md" ".copilot/agents/tech-lead.agent.md"
fi

if [[ "$HAS_CODEX" -eq 1 ]]; then
  apply_symlink "$AGENTS_HOME/AGENTS.md" ".codex/AGENTS.md"
fi

if [[ "$HAS_AGY" -eq 1 ]]; then
  apply_symlink "$AGENTS_HOME/AGENTS.md" ".gemini/AGENTS.md"
  apply_symlink "$AGENTS_HOME/agents/tech-lead.md" ".gemini/config/agents/tech-lead/agent.md"
  for skill in "${SKILL_NAMES[@]}"; do
    if [[ "$skill" == "hc" || "$skill" == "herdr-app" ]]; then
      if ! skill_manual_ready "$skill"; then
        printf '[warn]    Skipping %s/.gemini/config/skills/%s: %s/skills/%s/SKILL.md not generated yet (install %s and re-run).\n' \
          "$HOME" "$skill" "$AGENTS_HOME" "$skill" "$skill"
        continue
      fi
    fi
    apply_symlink "$AGENTS_HOME/skills/$skill" ".gemini/config/skills/$skill"
  done
fi

if [[ "$HAS_CLAUDE" -eq 1 ]]; then
  apply_symlink "$AGENTS_HOME/agents/tech-lead.md" ".claude/agents/tech-lead.md"
  for skill in "${SKILL_NAMES[@]}"; do
    if [[ "$skill" == "hc" || "$skill" == "herdr-app" ]]; then
      if ! skill_manual_ready "$skill"; then
        printf '[warn]    Skipping %s/.claude/skills/%s: %s/skills/%s/SKILL.md not generated yet (install %s and re-run).\n' \
          "$HOME" "$skill" "$AGENTS_HOME" "$skill" "$skill"
        continue
      fi
    fi
    apply_symlink "$AGENTS_HOME/skills/$skill" ".claude/skills/$skill"
  done
fi

case "$CLAUDE_ACTION" in
  ok)
    printf '[ok]      %s already imports @~/.agents/AGENTS.md\n' "$CLAUDE_MD"
    ;;
  prepend)
    log_action "Prepend '@~/.agents/AGENTS.md' to regular file $CLAUDE_MD (preserving BOM, line endings, and mode)"
    if [[ "$DRY_RUN" -eq 0 ]]; then
      tmp="$(mktemp "$HOME/.claude/.CLAUDE.md.XXXXXX")"
      cp -p -- "$CLAUDE_MD" "$tmp"
      eol=$'\n'
      [[ "$CLAUDE_USE_CRLF" -eq 1 ]] && eol=$'\r\n'
      if [[ "$CLAUDE_HAS_BOM" -eq 1 ]]; then
        {
          printf '\357\273\277@~/.agents/AGENTS.md%s%s' "$eol" "$eol"
          tail -c +4 -- "$CLAUDE_MD"
        } > "$tmp"
      else
        {
          printf '@~/.agents/AGENTS.md%s%s' "$eol" "$eol"
          cat -- "$CLAUDE_MD"
        } > "$tmp"
      fi
      mv -f -- "$tmp" "$CLAUDE_MD"
    fi
    ;;
  create)
    log_action "Create $CLAUDE_MD with '@~/.agents/AGENTS.md'"
    if [[ "$DRY_RUN" -eq 0 ]]; then
      mkdir -p -- "$HOME/.claude"
      (
        set -C
        printf '@~/.agents/AGENTS.md\n' > "$CLAUDE_MD"
      )
    fi
    ;;
esac

echo ""
if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "=== Dry-run complete (no files changed) ==="
else
  echo "=== Install complete ==="
fi
echo "Next steps (see START-HERE.md):"
echo "  1. Fill configuration placeholders, verify permissions, and confirm delegation in ~/.agents/agents/tech-lead.md (keep n=0)."
if [[ "$SKIP_HERDR" -eq 0 ]]; then
  echo "  2. Configure ~/.config/herdr-core/config.toml, generate templates from herdr/templates/, and merge ~/.config/herdr-app/programs.json."
  echo "  3. Add optional shell shortcuts (cltl / atl / ctl) to your shell profile (~/.zshrc or overlay)."
else
  echo "  2. Add optional shell shortcuts (cltl / atl / ctl) to your shell profile (~/.zshrc or overlay)."
fi
