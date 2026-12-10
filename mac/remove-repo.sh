#!/bin/bash
# Stops and removes this Mac's runner for one repository.
#   mac/remove-repo.sh OWNER/REPO
# Asks for a removal token: Settings > Actions > Runners > (the runner) > Remove, or in your own account
#   gh api -X POST repos/OWNER/REPO/actions/runners/remove-token --jq .token
set -euo pipefail
[ $# -eq 1 ] && [[ "$1" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
DIR="$HOME/actions-runners/${1/\//-}"
[ -d "$DIR" ] || { echo "No runner for $1 in $DIR." >&2; exit 1; }
cd "$DIR"
./svc.sh stop || true
./svc.sh uninstall || true
read -r -s -p "Removal token for $1 (input hidden): " TOKEN
echo
./config.sh remove --token "$TOKEN"
unset TOKEN
cd "$HOME"
rm -rf "$DIR" "$HOME/actions-runners/hooks/${1/\//-}.sh"
echo "Removed the runner for $1."
