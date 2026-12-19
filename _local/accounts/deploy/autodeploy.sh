#!/usr/bin/env bash
# Deploy the merged main branch of the (public) planner repo to this Pi, the same way it was done by hand:
# stage a copy, run the tests on it, swap it in (keeping planner.prev-<old commit>), restart, health-check,
# and swap back if the new copy does not come up. No GitHub credential is needed: the repo is public and
# only `main` is ever fetched, so unreviewed PR code never runs here.
#
# Runs as the dashboard user from accounts-autodeploy.timer. Every path can be overridden by env var
# (used by the rehearsal, never in production).
set -euo pipefail

REPO_URL=${AUTODEPLOY_REPO_URL:-https://github.com/yyoon62/young-and-nanami-wedding-planner.git}
LIVE=${AUTODEPLOY_LIVE:-$HOME/planner}
STAGING=${AUTODEPLOY_STAGING:-$HOME/planner.staging}
CACHE=${AUTODEPLOY_CACHE:-$HOME/.cache/planner-autodeploy}
SERVICE=${AUTODEPLOY_SERVICE:-accounts-dashboard.service}
HEALTH_URL=${AUTODEPLOY_HEALTH_URL:-http://127.0.0.1:8765/}
PY=${AUTODEPLOY_PYTHON:-$HOME/.local/share/planner-accounts-venv/bin/python}
TESTS_CMD=${AUTODEPLOY_TESTS_CMD:-"$PY -m unittest discover"}

log() { printf '%s\n' "$*"; }

mkdir -p "$CACHE"
exec 9>"$CACHE/lock"
flock -n 9 || { log "another deploy is running; skipping"; exit 0; }

[ -d "$CACHE/repo.git" ] || git init --quiet --bare "$CACHE/repo.git"
g() { git -C "$CACHE/repo.git" "$@"; }
g fetch --quiet "$REPO_URL" "+refs/heads/main:refs/heads/main"
new=$(g rev-parse main)
cur=$(awk '{print $1; exit}' "$LIVE/DEPLOYED_COMMIT" 2>/dev/null || true)

if [ -n "$cur" ] && [[ $new == "$cur"* ]]; then exit 0; fi
# A commit that already failed is not retried until main moves.
if [ "$(cat "$CACHE/failed-commit" 2>/dev/null || true)" = "$new" ]; then exit 0; fi

# Commits that only touch the static site (GitHub Pages deploys those) need no restart here.
if [ -n "$cur" ] && g cat-file -e "$cur^{commit}" 2>/dev/null \
   && g diff --quiet "$cur" "$new" -- _local/accounts; then
  exit 0
fi

fail() { log "DEPLOY FAILED for ${new:0:7}: $1"; echo "$new" > "$CACHE/failed-commit"; exit 1; }

log "deploying ${new:0:7} (live: ${cur:-unknown})"
rm -rf "$STAGING"; mkdir -p "$STAGING"
g archive --format=tar "$new" _local/accounts | tar -x -C "$STAGING"

# Tests run on the staged copy with a scratch HOME so they can never touch real dashboard data.
scratch=$(mktemp -d); trap 'rm -rf "$scratch"' EXIT
if ! ( cd "$STAGING/_local/accounts" && HOME=$scratch TMPDIR=$scratch eval "$TESTS_CMD" ) >"$CACHE/last-tests.log" 2>&1; then
  tail -n 30 "$CACHE/last-tests.log"
  rm -rf "$STAGING"
  fail "tests failed on the staged copy (full log: $CACHE/last-tests.log)"
fi

subject=$(g log -1 --format=%s "$new")
echo "${new:0:7} (auto-deploy: $subject) deployed $(date -Is)" > "$STAGING/DEPLOYED_COMMIT"

prev="$LIVE.prev-${cur:-unknown}"
systemctl --user stop "$SERVICE"
rm -rf "$prev"
mv "$LIVE" "$prev"
mv "$STAGING" "$LIVE"
systemctl --user start "$SERVICE"

healthy() {
  for _ in $(seq 1 15); do
    sleep 2
    systemctl --user is-active --quiet "$SERVICE" || continue
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "$HEALTH_URL" || true)
    # Hosted mode answers 4xx without a sign-in; anything but no answer or a 5xx means the app is up.
    [[ $code =~ ^[1-4][0-9][0-9]$ ]] && return 0
  done
  return 1
}

if healthy; then
  rm -f "$CACHE/failed-commit"
  log "deployed ${new:0:7}; previous copy kept at $prev"
else
  log "new copy did not come up; rolling back to ${cur:-previous}"
  systemctl --user stop "$SERVICE" || true
  mv "$LIVE" "$LIVE.failed-${new:0:7}"
  mv "$prev" "$LIVE"
  systemctl --user start "$SERVICE"
  fail "health check failed; rolled back (failed copy at $LIVE.failed-${new:0:7})"
fi
