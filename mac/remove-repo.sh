#!/bin/bash
# Stops and removes this Mac's runner for one repository.
#   mac/remove-repo.sh OWNER/REPO [--local]
# Asks for a removal token: Settings > Actions > Runners > (the runner) > Remove, or in your own account
#   gh api -X POST repos/OWNER/REPO/actions/runners/remove-token --jq .token
# Pass --local (for example after a repository moved to another owner, when GitHub returns 404) to skip
# deregistering on GitHub and only stop the service and remove the local files.
set -euo pipefail
usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] && [ $# -le 2 ] || usage
REPO="$1"; shift
LOCAL=0
if [ $# -eq 1 ]; then
  [ "$1" = "--local" ] && LOCAL=1 || usage
fi
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || usage
SLUG="${REPO/\//-}"
DIR="$HOME/actions-runners/$SLUG"
[ -d "$DIR" ] || { echo "No runner for $REPO in $DIR." >&2; exit 1; }
cd "$DIR"
PLIST="$(cat .service 2>/dev/null || true)"
./svc.sh stop || true
./svc.sh uninstall || true
if [ "$LOCAL" = 0 ]; then
  read -r -s -p "Removal token for $REPO (input hidden): " TOKEN
  echo
  if ! ./config.sh remove --token "$TOKEN"; then
    unset TOKEN
    echo "GitHub deregistration failed (for example, if the repository moved to another owner or the runner was already removed)." >&2
    echo "Re-run with --local to remove the local files anyway: $0 $REPO --local" >&2
    exit 1
  fi
  unset TOKEN
fi
cd "$HOME"
rm -rf "$DIR" "$HOME/actions-runners/hooks/$SLUG.sh"
if [ -n "$PLIST" ] && [ -f "$PLIST" ]; then
  rm -f "$PLIST"
fi
shopt -s nullglob
for f in "$HOME/Library/LaunchAgents/actions.runner.$SLUG."*.plist; do
  rm -f "$f"
done
if [ "$LOCAL" = 1 ]; then
  echo "Removed the local runner files for $REPO. Remove any stale runner on GitHub, or re-add with mac/add-repo.sh (which passes --replace)."
else
  echo "Removed the runner for $REPO."
fi
