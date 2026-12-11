#!/usr/bin/env bash
#
# update-holonbridge.sh — update a running holon-bridge-python install on an
# AWS (Ubuntu/Debian) host: fetch, install, restart, health-check, and roll
# back automatically if the new version does not come up healthy.
#
# Runs ON the instance. To trigger it from your own machine, use
# deploy_aws.py (same directory), which ships this file over SSM or SSH.
#
# Usage:
#   update-holonbridge.sh [--ref <branch|tag|sha>] [--check] [--run-tests]
#                         [--stash] [--force] [--allow-downgrade]
#                         [--no-restart] [--rollback]
#
#   --ref REF           what to deploy (default: main)
#   --check             dry run: show what would change, then stop
#   --run-tests         run the test suite after install and before the restart
#   --stash             stash local edits to tracked files instead of refusing
#   --force             proceed (and restart) even when already on the target
#   --allow-downgrade   permit a target that is older than what is running
#   --no-restart        install only; leave the running processes alone
#   --rollback          return to the revision that was running before the
#                       last update (running it twice flips back again)
#
# What it touches: the checkout in INSTALL_DIR, its venv, and the bridge and
# MCP systemd units. It never touches Fuseki, Fluree, .env, datasets, or the
# restart helper, and it does not write anything under INSTALL_DIR that git
# would see (its state lives inside .git/).
#
# Assumptions (override with environment variables):
#   INSTALL_DIR   /opt/holon-bridge-python   (as built by build-holonbridge-ubuntu.sh)
#   VENV          found from the units' ExecStart, else INSTALL_DIR/.venv,
#                 else /opt/holon-venv; checked for pip before anything changes
#   BRIDGE_UNIT   holonbridge.service        (REST layer,  /health on HOLONBRIDGE_PORT)
#   MCP_UNIT      holonbridge-mcp.service    (MCP layer,   /mcp on MCP_PORT)
#   A unit that does not exist is skipped, and at least one must exist.
#   Run as root (SSM does) or as the account that owns INSTALL_DIR with
#   passwordless sudo for systemctl. Git and pip always run as the owner.
#
# The whole body sits inside main() and ends in `exit`, so git rewriting this
# very file during the checkout cannot corrupt the running shell.

set -uo pipefail

RESTARTED="false"   # set once the first service restart has been issued

main() {
  # --- configuration --------------------------------------------------------
  INSTALL_DIR="${INSTALL_DIR:-/opt/holon-bridge-python}"
  VENV="${VENV:-}"                      # empty: found from the running units (see resolve_venv)
  REMOTE="${REMOTE:-origin}"
  EXTRAS="${HOLONBRIDGE_EXTRAS:-mcp,shacl,dev}"
  BRIDGE_UNIT="${BRIDGE_UNIT:-holonbridge.service}"
  MCP_UNIT="${MCP_UNIT:-holonbridge-mcp.service}"
  SMOKE_IMPORTS="${SMOKE_IMPORTS:-holonbridge.server holonbridge_mcp.server}"
  HEALTH_WAIT="${HEALTH_WAIT:-60}"      # seconds to wait for each service
  SETTLE="${SETTLE:-5}"                 # seconds the services must stay up
  KEEP_BACKUPS="${KEEP_BACKUPS:-5}"

  local ref="main" check="false" run_tests="false" stash="false" force="false"
  local allow_downgrade="false" no_restart="false" do_rollback="false"
  while (( $# )); do
    case "$1" in
      --ref)             ref="${2:?--ref needs a value}"; shift ;;
      --check)           check="true" ;;
      --run-tests)       run_tests="true" ;;
      --stash)           stash="true" ;;
      --force)           force="true" ;;
      --allow-downgrade) allow_downgrade="true" ;;
      --no-restart)      no_restart="true" ;;
      --rollback)        do_rollback="true" ;;
      -h|--help)         sed -n '2,38p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; return 0 ;;
      *)                 echo "unknown argument: $1" >&2; return 2 ;;
    esac
    shift
  done

  # --- identity: who owns the checkout, how to run things as them -----------
  [[ -d "$INSTALL_DIR/.git" ]] || { echo "ERROR: $INSTALL_DIR is not a git checkout" >&2; return 1; }
  OWNER="$(stat -c %U "$INSTALL_DIR")"
  if (( EUID == 0 )); then
    SYSTEMCTL=(systemctl)
    if [[ "$OWNER" == "root" ]]; then
      AS_OWNER=()
    elif command -v runuser >/dev/null 2>&1; then
      AS_OWNER=(runuser -u "$OWNER" --)
    else
      AS_OWNER=(sudo -u "$OWNER" -H)
    fi
  else
    if [[ "$(id -un)" != "$OWNER" ]]; then
      echo "ERROR: $INSTALL_DIR belongs to '$OWNER'; run as that user or as root" >&2
      return 1
    fi
    SYSTEMCTL=(sudo -n systemctl)
    AS_OWNER=()
  fi

  GIT_DIR_PATH="$INSTALL_DIR/.git"
  STATE_DIR="$GIT_DIR_PATH/holonbridge-update"
  as_owner mkdir -p "$STATE_DIR/backups"
  LOG_FILE="$STATE_DIR/update.log"
  # Create these as the owner, so a root run (SSM) cannot leave root-owned
  # files that later non-root runs are unable to append to or lock.
  as_owner touch "$LOG_FILE" "$STATE_DIR/lock"
  exec > >(tee -a "$LOG_FILE") 2>&1

  # One update at a time.
  exec 9>"$STATE_DIR/lock"
  if ! flock -n 9; then
    echo "ERROR: another update is already running (lock: $STATE_DIR/lock)" >&2
    return 1
  fi

  log "=== $(date -u +%FT%TZ) update-holonbridge on $(hostname) (owner $OWNER, ref $ref) ==="

  # --- discover units and ports ---------------------------------------------
  UNITS=()
  local u
  for u in "$BRIDGE_UNIT" "$MCP_UNIT"; do
    if "${SYSTEMCTL[@]}" cat "$u" >/dev/null 2>&1; then UNITS+=("$u"); else warn "unit $u not found — skipping it"; fi
  done
  if (( ${#UNITS[@]} == 0 )) && [[ "$no_restart" != "true" && "$check" != "true" ]]; then
    echo "ERROR: neither $BRIDGE_UNIT nor $MCP_UNIT exists. Set BRIDGE_UNIT / MCP_UNIT, or use --no-restart." >&2
    return 1
  fi
  BRIDGE_PORT="${HOLONBRIDGE_PORT:-$(read_env HOLONBRIDGE_PORT)}"; BRIDGE_PORT="${BRIDGE_PORT:-3031}"
  MCP_PORT="${MCP_PORT:-$(read_env MCP_PORT)}";                     MCP_PORT="${MCP_PORT:-3032}"
  PUBLIC_URL="${MCP_PUBLIC_URL:-$(read_env MCP_PUBLIC_URL)}"
  resolve_venv || return 1

  # --- where we are, where we are going -------------------------------------
  local cur_rev cur_branch
  cur_rev="$(git_o rev-parse HEAD)" || return 1
  cur_branch="$(git_o symbolic-ref -q --short HEAD || true)"

  if [[ "$do_rollback" == "true" ]]; then
    [[ -s "$STATE_DIR/previous-rev" ]] || { echo "ERROR: no previous revision recorded" >&2; return 1; }
    local prev_rev prev_branch
    prev_rev="$(cat "$STATE_DIR/previous-rev")"; prev_branch="$(cat "$STATE_DIR/previous-branch" 2>/dev/null || true)"
    git_o cat-file -e "${prev_rev}^{commit}" 2>/dev/null || { echo "ERROR: recorded revision $prev_rev is gone from this clone" >&2; return 1; }
    if [[ "$prev_rev" == "$cur_rev" ]]; then
      log "Already on the recorded previous revision ($(short "$cur_rev")); nothing to roll back to."
      return 0
    fi
    log "Rolling back $(short "$cur_rev") -> $(short "$prev_rev")"
    remember "$cur_rev" "$cur_branch"
    if apply_rev "$prev_rev" "$prev_branch" "false" "$no_restart"; then
      history_add "$cur_rev" "$prev_rev" "rollback-ok"; summary "$prev_rev"; return 0
    fi
    history_add "$cur_rev" "$prev_rev" "rollback-FAILED"
    echo "ERROR: rollback failed at stage '$FAIL_STAGE'. Services may be down — see $LOG_FILE" >&2
    return 1
  fi

  log "Fetching $REMOTE..."
  git_o fetch --tags --prune "$REMOTE" || { echo "ERROR: git fetch failed" >&2; return 1; }

  local target branch_mode="false"
  if git_o rev-parse --verify -q "refs/remotes/$REMOTE/$ref" >/dev/null; then
    target="$(git_o rev-parse "refs/remotes/$REMOTE/$ref")"; branch_mode="true"
  elif target="$(git_o rev-parse --verify -q "${ref}^{commit}")"; then
    :
  else
    echo "ERROR: '$ref' is not a branch on $REMOTE, a tag, or a commit" >&2; return 1
  fi

  local relation="diverged"
  if [[ "$target" == "$cur_rev" ]]; then relation="same"
  elif git_o merge-base --is-ancestor "$cur_rev" "$target"; then relation="ahead"
  elif git_o merge-base --is-ancestor "$target" "$cur_rev"; then relation="behind"; fi

  describe_change "$cur_rev" "$target" "$relation"

  if [[ "$relation" == "same" && "$force" != "true" ]]; then
    log "Already on $(short "$target"); nothing to do (use --force to reinstall and restart)."
    return 0
  fi
  if [[ "$relation" == "behind" && "$allow_downgrade" != "true" ]]; then
    echo "ERROR: $ref ($(short "$target")) is OLDER than what is running. Use --allow-downgrade, or --rollback." >&2
    return 1
  fi
  if [[ "$relation" == "diverged" && "$branch_mode" == "true" && "$force" != "true" ]]; then
    echo "ERROR: local HEAD and $REMOTE/$ref have diverged (not a fast-forward). Inspect the checkout, or use --force." >&2
    return 1
  fi

  if [[ "$check" == "true" ]]; then log "--check: stopping here, nothing changed."; return 0; fi

  # --- local edits ----------------------------------------------------------
  if [[ -n "$(git_o status --porcelain --untracked-files=no)" ]]; then
    if [[ "$stash" == "true" ]]; then
      git_o stash push -m "holonbridge-update $(date -u +%FT%TZ)" >/dev/null || return 1
      warn "tracked local edits stashed (git stash list)"
    else
      echo "ERROR: tracked files in $INSTALL_DIR have local edits (re-run with --stash to set them aside):" >&2
      git_o status --short --untracked-files=no >&2
      return 1
    fi
  fi

  # --- apply, and undo on failure -------------------------------------------
  backup_state
  # Keep the old "previous revision" record, so a failed attempt that we undo
  # ourselves does not overwrite it with the revision we just returned to.
  local old_prev_rev old_prev_branch
  old_prev_rev="$(cat "$STATE_DIR/previous-rev" 2>/dev/null || true)"
  old_prev_branch="$(cat "$STATE_DIR/previous-branch" 2>/dev/null || true)"
  remember "$cur_rev" "$cur_branch"
  local target_branch=""; [[ "$branch_mode" == "true" ]] && target_branch="$ref"

  if apply_rev "$target" "$target_branch" "$run_tests" "$no_restart"; then
    history_add "$cur_rev" "$target" "ok"
    summary "$target"
    return 0
  fi

  local failed_at="$FAIL_STAGE" rb_no_restart="$no_restart"
  # If the failure came before any restart, the running processes still hold
  # the old code: put the files back and leave the services alone.
  [[ "$RESTARTED" != "true" ]] && rb_no_restart="true"
  echo "ERROR: update failed at stage '$failed_at'. Rolling back to $(short "$cur_rev")..." >&2
  if apply_rev "$cur_rev" "$cur_branch" "false" "$rb_no_restart"; then
    [[ -n "$old_prev_rev" ]] && remember "$old_prev_rev" "$old_prev_branch"
    history_add "$cur_rev" "$target" "failed-at-$failed_at-rolled-back"
    echo "Rolled back to $(short "$cur_rev"); the previous version is running again. Details: $LOG_FILE" >&2
  else
    history_add "$cur_rev" "$target" "failed-at-$failed_at-ROLLBACK-FAILED"
    echo "ERROR: rollback ALSO failed at stage '$FAIL_STAGE'. Services may be down — see $LOG_FILE" >&2
  fi
  return 1
}

# --- helpers ----------------------------------------------------------------

log()  { echo "[update-holonbridge] $*"; }
warn() { echo "[update-holonbridge] WARNING: $*" >&2; }
short(){ echo "${1:0:9}"; }
as_owner() { "${AS_OWNER[@]}" "$@"; }
git_o()    { as_owner git -C "$INSTALL_DIR" "$@"; }

# Which venv the services really run from. In order: VENV if set; the venv
# holding the executable in a unit's ExecStart (what systemd actually runs);
# INSTALL_DIR/.venv (what build-holonbridge-ubuntu.sh makes); /opt/holon-venv.
# Fails before anything changes if the chosen venv has no pip, so a wrong
# guess can never leave a half-done checkout behind.
resolve_venv() {
  local source="VENV" cand="" u exe dir
  if [[ -z "$VENV" ]]; then
    for u in "${UNITS[@]}"; do
      exe="$("${SYSTEMCTL[@]}" show -p ExecStart --value "$u" 2>/dev/null \
             | sed -n 's/.*path=\([^ ;]*\).*/\1/p' | head -n 1)"
      [[ -n "$exe" ]] || continue
      dir="$(dirname "$exe")"
      if [[ -x "$dir/pip" && -x "$dir/python" ]]; then
        cand="$(dirname "$dir")"; source="unit $u"; break
      fi
    done
    if [[ -z "$cand" ]]; then
      for dir in "$INSTALL_DIR/.venv" /opt/holon-venv; do
        if [[ -x "$dir/bin/pip" ]]; then cand="$dir"; source="default"; break; fi
      done
    fi
    VENV="${cand:-$INSTALL_DIR/.venv}"
  fi
  if [[ ! -x "$VENV/bin/pip" ]]; then
    echo "ERROR: no pip at $VENV/bin/pip (venv from $source). Set VENV to the venv the services run from." >&2
    return 1
  fi
  log "Venv    : $VENV  (from $source)"
}

read_env() {  # $1 = key; prints the value from INSTALL_DIR/.env (unquoted) or nothing
  local f="$INSTALL_DIR/.env"; [[ -f "$f" ]] || return 0
  grep -E "^$1=" "$f" | tail -n1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'\$//"
}

pkg_version() {  # version string from pyproject.toml at a revision
  git_o show "$1:pyproject.toml" 2>/dev/null | grep -m1 -E '^version\s*=' | sed -E 's/.*"([^"]+)".*/\1/'
}

remember() {  # $1 = rev, $2 = branch (may be empty)
  printf '%s\n' "$1" | as_owner tee "$STATE_DIR/previous-rev" >/dev/null
  printf '%s\n' "$2" | as_owner tee "$STATE_DIR/previous-branch" >/dev/null
}

history_add() {  # from, to, outcome
  printf '%s  %s -> %s  %s\n' "$(date -u +%FT%TZ)" "$(short "$1")" "$(short "$2")" "$3" \
    | as_owner tee -a "$STATE_DIR/history.log" >/dev/null
}

describe_change() {  # $1 current, $2 target, $3 relation
  local cur="$1" tgt="$2" rel="$3"
  log "Running : $(short "$cur")  version $(pkg_version "$cur")"
  log "Target  : $(short "$tgt")  version $(pkg_version "$tgt")   ($rel)"
  [[ "$rel" == "same" ]] && return 0
  local n; n="$(git_o rev-list --count "$cur..$tgt" 2>/dev/null || echo '?')"
  log "Incoming commits: $n"
  git_o log --oneline --no-decorate -n 40 "$cur..$tgt" 2>/dev/null | sed 's/^/    /'
  git_o diff --stat --stat-width=100 "$cur" "$tgt" 2>/dev/null | tail -n 25 | sed 's/^/    /'
  if git_o diff --name-only "$cur" "$tgt" | grep -qE '^(pyproject\.toml|constraints\.txt)$'; then
    log "Dependencies change in this update (pyproject.toml / constraints.txt)."
  fi
  if git_o diff --name-only "$cur" "$tgt" | grep -qE '^\.env\.example$'; then
    warn ".env.example changed — new settings may need adding to $INSTALL_DIR/.env (the update never edits .env)"
  fi
}

backup_state() {
  local dir="$STATE_DIR/backups/$(date -u +%Y%m%dT%H%M%SZ)"
  as_owner mkdir -p "$dir"
  [[ -f "$INSTALL_DIR/.env" ]] && as_owner install -m 0600 "$INSTALL_DIR/.env" "$dir/.env"
  as_owner "$VENV/bin/pip" freeze 2>/dev/null | as_owner tee "$dir/pip-freeze.txt" >/dev/null || true
  log "Backed up .env and pip freeze to $dir"
  local old
  while IFS= read -r old; do [[ -n "$old" ]] && as_owner rm -rf "$old"; done \
    < <(ls -1dt "$STATE_DIR"/backups/*/ 2>/dev/null | tail -n +$((KEEP_BACKUPS + 1)))
}

# apply_rev REV BRANCH RUN_TESTS NO_RESTART — returns 0 on success, 1 on failure
# with FAIL_STAGE set to the stage that failed.
apply_rev() {
  local rev="$1" branch="$2" run_tests="$3" no_restart="$4"
  FAIL_STAGE=""

  log "Checking out $(short "$rev")${branch:+ (branch $branch)}..."
  if [[ -n "$branch" ]]; then git_o checkout -q -B "$branch" "$rev"; else git_o checkout -q --detach "$rev"; fi \
    || { FAIL_STAGE="checkout"; return 1; }

  log "Installing dependencies (extras: $EXTRAS)..."
  local -a cargs=(); [[ -f "$INSTALL_DIR/constraints.txt" ]] && cargs=(-c constraints.txt)
  ( cd "$INSTALL_DIR" && as_owner "$VENV/bin/pip" install --quiet "${cargs[@]}" -e ".[${EXTRAS}]" ) \
    || { FAIL_STAGE="pip-install"; return 1; }
  ( cd "$INSTALL_DIR" && as_owner "$VENV/bin/pip" check ) >/dev/null 2>&1 \
    || warn "pip check reports conflicting requirements (continuing)"

  log "Import smoke test: $SMOKE_IMPORTS"
  # shellcheck disable=SC2086
  ( cd "$INSTALL_DIR" && as_owner "$VENV/bin/python" -c \
      'import importlib, sys; [importlib.import_module(m) for m in sys.argv[1:]]' $SMOKE_IMPORTS ) \
    || { FAIL_STAGE="import-smoke"; return 1; }

  if [[ "$run_tests" == "true" ]]; then
    log "Running the test suite..."
    ( cd "$INSTALL_DIR" && as_owner "$VENV/bin/python" -m pytest -q -x -p no:cacheprovider ) \
      || { FAIL_STAGE="tests"; return 1; }
  fi

  if [[ "$no_restart" == "true" ]]; then
    log "Restart skipped: the running processes were not touched and still hold whatever version they loaded."
    return 0
  fi

  local unit
  for unit in "${UNITS[@]}"; do   # bridge first (listed first), then MCP, which calls it
    RESTARTED="true"
    log "Restarting $unit..."
    # 9>&- : never let a restarted service inherit the update lock's descriptor.
    "${SYSTEMCTL[@]}" restart "$unit" 9>&- || { FAIL_STAGE="restart-$unit"; return 1; }
    if [[ "$unit" == "$BRIDGE_UNIT" ]]; then
      wait_bridge || { FAIL_STAGE="health-bridge"; return 1; }
    else
      wait_mcp || { FAIL_STAGE="health-mcp"; return 1; }
    fi
  done

  log "Letting the services settle for ${SETTLE}s..."
  sleep "$SETTLE"
  for unit in "${UNITS[@]}"; do
    "${SYSTEMCTL[@]}" is-active --quiet "$unit" || { FAIL_STAGE="crashed-$unit"; return 1; }
  done
  [[ " ${UNITS[*]} " == *" $BRIDGE_UNIT "* ]] && { bridge_ok || { FAIL_STAGE="health-bridge-after-settle"; return 1; }; }
  public_check
  return 0
}

bridge_ok() { curl -fsS --max-time 5 "http://127.0.0.1:${BRIDGE_PORT}/health" 2>/dev/null | grep -Eq '"ok"[[:space:]]*:[[:space:]]*true'; }

mcp_code() { curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:${MCP_PORT}/mcp" 2>/dev/null || true; }
mcp_ok()   { local c; c="$(mcp_code)"; [[ "$c" =~ ^[1-4][0-9][0-9]$ ]]; }   # any real HTTP answer below 500

wait_until() {  # $1 label, $2... command
  local label="$1"; shift; local waited=0
  until "$@"; do
    sleep 1; waited=$((waited + 1))
    if (( waited >= HEALTH_WAIT )); then echo "ERROR: $label not healthy after ${HEALTH_WAIT}s" >&2; return 1; fi
  done
  log "$label healthy (${waited}s)"
}
wait_bridge() { wait_until "REST bridge :${BRIDGE_PORT}/health" bridge_ok; }
wait_mcp()    { wait_until "MCP layer :${MCP_PORT}/mcp" mcp_ok; }

public_check() {  # advisory only: the proxy/tunnel is not something an update changes
  [[ -n "$PUBLIC_URL" ]] || return 0
  local c; c="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${PUBLIC_URL%/}/mcp" 2>/dev/null || true)"
  if [[ "$c" =~ ^[1-4][0-9][0-9]$ ]]; then log "Public endpoint ${PUBLIC_URL%/}/mcp answers (HTTP $c)"
  else warn "public endpoint ${PUBLIC_URL%/}/mcp answered '$c' — check the proxy/tunnel (not rolled back for this)"; fi
}

summary() {
  log "Done. Now on $(short "$1"), version $(pkg_version "$1")."
  log "Log: $LOG_FILE    History: $STATE_DIR/history.log"
  log "Undo with:  $0 --rollback"
}

main "$@"
exit $?
