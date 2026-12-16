#!/usr/bin/env bash
# Compare with an upstream Git repository, merge new commits, and keep local code on conflicts.
set -uo pipefail

UPSTREAM_URL="${TELA_UPSTREAM_URL:-https://github.com/panxxpan/Tela-H3-Studio.git}"
BRANCH="main"
LOG_FILE="${TELA_SYNC_LOG:-}"
CHECK_ONLY=0

usage() {
  cat <<'EOF'
Usage: ./sync_upstream.sh [options]

Options:
  --check             Fetch and report only; do not merge, stash, or create a backup branch.
  --branch <name>     Upstream branch (default: main).
  --upstream <url>    Upstream Git URL.
  --log <path>        Log file (default: <repo>/upstream-pull.log).
  -h, --help          Show this help.

Environment:
  TELA_UPSTREAM_URL, TELA_SYNC_LOG

The script never pushes. Merge conflicts keep the current branch's file version.
Dirty-worktree changes are stashed and restored; restore conflicts keep the stashed local version.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check) CHECK_ONLY=1; shift ;;
    --branch) BRANCH="${2:?--branch requires a value}"; shift 2 ;;
    --upstream) UPSTREAM_URL="${2:?--upstream requires a value}"; shift 2 ;;
    --log) LOG_FILE="${2:?--log requires a value}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

ROOT="$(git rev-parse --show-toplevel 2>/dev/null || true)"
if [[ -z "$ROOT" ]]; then
  echo "ERROR: current directory is not inside a Git worktree." >&2
  exit 2
fi
cd "$ROOT" || exit 2

CURRENT_BRANCH="$(git symbolic-ref --short -q HEAD || true)"
if [[ -z "$CURRENT_BRANCH" ]]; then
  echo "ERROR: detached HEAD is not supported; checkout a local branch first." >&2
  exit 2
fi

if [[ -z "$LOG_FILE" ]]; then
  LOG_FILE="$ROOT/upstream-pull.log"
elif [[ "$LOG_FILE" != /* ]]; then
  LOG_FILE="$ROOT/$LOG_FILE"
fi
mkdir -p "$(dirname "$LOG_FILE")" || {
  echo "ERROR: cannot create log directory for $LOG_FILE" >&2
  exit 2
}
touch "$LOG_FILE" || {
  echo "ERROR: cannot write log $LOG_FILE" >&2
  exit 2
}

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOG_FILE"
}

run_logged() {
  log "+ $*"
  "$@" 2>&1 | tee -a "$LOG_FILE"
  return "${PIPESTATUS[0]}"
}

relative_path() {
  local abs
  abs="$(realpath "$1" 2>/dev/null || true)"
  if [[ -n "$abs" && "$abs" == "$ROOT/"* ]]; then
    printf '%s\n' "${abs#"$ROOT/"}"
  fi
}

SELF_REL="$(relative_path "$0")"
LOG_REL="$(relative_path "$LOG_FILE")"
PATH_EXCLUDES=()
[[ -n "$SELF_REL" ]] && PATH_EXCLUDES+=(":(exclude)$SELF_REL")
[[ -n "$LOG_REL" ]] && PATH_EXCLUDES+=(":(exclude)$LOG_REL")

dirty_status() {
  git status --porcelain --untracked-files=all -- . "${PATH_EXCLUDES[@]}"
}

STASH_CREATED=0
STASH_SHA=""
BACKUP_BRANCH=""

stash_ref_by_sha() {
  git stash list --format='%gd %H' | awk -v sha="$1" '$2 == sha { print $1; exit }'
}

restore_stash_after_abort() {
  [[ "$STASH_CREATED" == "1" ]] || return 0
  log "Restoring the original uncommitted changes after aborted merge..."
  if run_logged git stash pop; then
    STASH_CREATED=0
  else
    log "ERROR: automatic stash restore failed. Your changes remain in the stash; inspect 'git stash list'."
  fi
}

abort_failed_merge() {
  git merge --abort >/dev/null 2>&1 || true
  restore_stash_after_abort
}

# Resolve every unmerged path by selecting one complete side. The other side
# remains recoverable from Git objects and the pre-sync backup branch.
resolve_conflicts() {
  local side="$1"
  local -a paths=()
  local path
  mapfile -d '' -t paths < <(git diff --name-only -z --diff-filter=U)
  ((${#paths[@]} == 0)) && return 0
  for path in "${paths[@]}"; do
    log "CONFLICT: keeping $side version of: $path"
    if git checkout "--$side" -- "$path" >>"$LOG_FILE" 2>&1; then
      git add -- "$path" >>"$LOG_FILE" 2>&1 || return 1
    else
      # The preferred side may have deleted the file (modify/delete conflict).
      git rm -f -- "$path" >>"$LOG_FILE" 2>&1 || return 1
    fi
  done
  return 0
}

log "==================== upstream sync ===================="
log "repo=$ROOT branch=$CURRENT_BRANCH upstream=$UPSTREAM_URL upstream_branch=$BRANCH"
log "before=$(git rev-parse HEAD) log=$LOG_FILE"

if ! run_logged git fetch --no-tags "$UPSTREAM_URL" "$BRANCH"; then
  log "FAILED: git fetch failed; no local files were changed."
  exit 1
fi
UPSTREAM_SHA="$(git rev-parse --verify FETCH_HEAD^{commit} 2>/dev/null || true)"
if [[ -z "$UPSTREAM_SHA" ]]; then
  log "FAILED: could not resolve fetched commit."
  exit 1
fi
log "upstream=$UPSTREAM_SHA"

if git merge-base --is-ancestor "$UPSTREAM_SHA" HEAD; then
  log "NO UPDATE: $UPSTREAM_SHA is already contained in HEAD $(git rev-parse HEAD)."
  exit 0
fi
if ! MERGE_BASE="$(git merge-base HEAD "$UPSTREAM_SHA")"; then
  log "FAILED: local and upstream histories have no common ancestor; refusing to merge unrelated histories."
  exit 1
fi

read -r AHEAD BEHIND < <(git rev-list --left-right --count "HEAD...$UPSTREAM_SHA")
log "comparison: ahead=$AHEAD behind=$BEHIND merge_base=$MERGE_BASE"
run_logged git log --oneline --no-decorate "HEAD..$UPSTREAM_SHA" | head -n 80 | tee -a "$LOG_FILE"

if [[ "$CHECK_ONLY" == "1" ]]; then
  log "CHECK ONLY: updates available; nothing merged or changed."
  exit 0
fi

BACKUP_BRANCH="backup/pre-upstream-$(date '+%Y%m%d-%H%M%S')-$$"
if ! run_logged git branch "$BACKUP_BRANCH" HEAD; then
  log "FAILED: could not create backup branch $BACKUP_BRANCH."
  exit 1
fi
log "backup_branch=$BACKUP_BRANCH"

if [[ -n "$(dirty_status)" ]]; then
  STASH_MSG="tela-upstream-sync $(date '+%Y%m%d-%H%M%S') $$"
  log "Dirty worktree detected; stashing tracked and untracked changes (excluding this script and its log)."
  if ! run_logged git stash push --include-untracked -m "$STASH_MSG" -- . "${PATH_EXCLUDES[@]}"; then
    log "FAILED: git stash failed; merge was not started."
    exit 1
  fi
  STASH_SHA="$(git rev-parse stash@{0} 2>/dev/null || true)"
  STASH_CREATED=1
  log "stash_sha=$STASH_SHA"
fi

if ((AHEAD == 0)); then
  if ! run_logged git merge --ff-only "$UPSTREAM_SHA"; then
    log "FAILED: fast-forward merge failed. No conflict commit was created."
    restore_stash_after_abort
    exit 1
  fi
else
  merge_rc=0
  run_logged git merge --no-ff --no-commit "$UPSTREAM_SHA" || merge_rc=$?
  if [[ -z "$(git rev-parse -q --verify MERGE_HEAD)" ]]; then
    log "FAILED: merge did not start or stopped before conflicts could be resolved (for example, an untracked-file collision); rc=$merge_rc."
    abort_failed_merge
    exit 1
  fi
  if ! resolve_conflicts ours; then
    log "FAILED: could not resolve merge conflicts using the current branch."
    abort_failed_merge
    exit 1
  fi

  if [[ -n "$(git diff --name-only --diff-filter=U)" ]]; then
    log "FAILED: unresolved merge conflicts remain."
    abort_failed_merge
    exit 1
  fi
  if ! run_logged git commit --no-edit -m "merge: upstream/$BRANCH into $CURRENT_BRANCH; conflicts kept local"; then
    log "FAILED: merge commit failed (check Git identity or hooks); restoring pre-merge state."
    abort_failed_merge
    exit 1
  fi
fi

if [[ "$STASH_CREATED" == "1" ]]; then
  if run_logged git stash pop; then
    STASH_CREATED=0
  elif [[ -n "$(git diff --name-only --diff-filter=U)" ]]; then
    log "Restoring stashed work with conflicts; keeping the original local (stashed) file version."
    if resolve_conflicts theirs; then
      git reset -q
      STASH_REF="$(stash_ref_by_sha "$STASH_SHA")"
      if [[ -n "$STASH_REF" ]] && run_logged git stash drop "$STASH_REF"; then
        STASH_CREATED=0
        log "Stashed local changes restored; stash entry dropped after conflict resolution."
      else
        log "WARNING: changes restored, but stash entry could not be dropped; stash_sha=$STASH_SHA"
      fi
    else
      log "FAILED: could not resolve stash-restore conflicts. Merge commit is complete; stash_sha=$STASH_SHA remains."
      exit 1
    fi
  else
    log "FAILED: stash restore stopped without unmerged paths (possibly an untracked-file collision)."
    log "The upstream merge is committed; your original changes remain in stash_sha=$STASH_SHA. Resolve manually with 'git stash pop'."
    exit 1
  fi
fi

AFTER_SHA="$(git rev-parse HEAD)"
log "SUCCESS: before=$(git rev-parse "$BACKUP_BRANCH") after=$AFTER_SHA"
log "backup=$BACKUP_BRANCH stash_remaining=$STASH_CREATED"
run_logged git status --short --branch
log "Don't forget to run tests before pushing. This script did not push."
exit 0
