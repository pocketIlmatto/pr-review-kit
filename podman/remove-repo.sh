#!/bin/bash
# Stops and removes this host's Podman runner for one repository.
#   podman/remove-repo.sh OWNER/REPO [--local]
# Asks for a removal token: Settings > Actions > Runners > (the runner) > Remove, or
#   gh api -X POST repos/OWNER/REPO/actions/runners/remove-token --jq .token
# Pass --local (for example after a repository moved to another owner, when GitHub returns 404) to skip
# deregistering on GitHub and only stop the container and remove local state and volumes.
set -euo pipefail

usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] && [ $# -le 2 ] || usage
REPO="$1"; shift
LOCAL=0
if [ $# -eq 1 ]; then
  [ "$1" = "--local" ] && LOCAL=1 || usage
fi
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || usage

KIT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=podman/_common.sh
source "$KIT/podman/_common.sh"
require_podman

SDIR="$(state_dir "$REPO")"
VOL="$(runner_vol "$REPO")"
UNIT="$(unit_name "$REPO")"
if [ ! -d "$SDIR" ] && ! "$PODMAN" volume exists "$VOL"; then
  echo "No Podman runner for $REPO in $SDIR." >&2
  exit 1
fi

stop_runner "$REPO"

if [ "$LOCAL" = 0 ] && "$PODMAN" volume exists "$VOL"; then
  read -r -s -p "Removal token for $REPO (input hidden): " TOKEN
  echo
  if ! printf '%s\n' "$TOKEN" | "$PODMAN" run -i --rm "${PODMAN_HARDEN[@]}" -v "$VOL:/runner" "$IMAGE" \
    /bin/bash -euo pipefail -c 'IFS= read -r TOKEN; exec ./config.sh remove --token "$TOKEN"'; then
    unset TOKEN
    echo "GitHub deregistration failed (for example, if the repository moved to another owner or the runner was already removed)." >&2
    echo "Re-run with --local to remove the local container, volume and files anyway: $0 $REPO --local" >&2
    exit 1
  fi
  unset TOKEN
fi

rm -f "$SYSTEMD_DIR/$UNIT"
if has_systemd_user; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
fi
"$PODMAN" volume rm -f "$VOL" >/dev/null 2>&1 || true
rm -rf "$SDIR"

if [ "$LOCAL" = 1 ]; then
  echo "Removed the local Podman runner for $REPO. Remove any stale runner on GitHub, or re-add with podman/add-repo.sh (which passes --replace)."
else
  echo "Removed the Podman runner for $REPO."
fi
