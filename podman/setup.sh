#!/bin/bash
# One-time setup for running pr-review-kit in rootless Podman on Linux:
# builds the container image, creates the persistent agy home volume, and opens an interactive shell inside the
# container so you can install the Antigravity CLI (agy) and sign in with your Google account.
#
#   podman/setup.sh [--build-only]
set -euo pipefail

usage() { sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
BUILD_ONLY=0
if [ $# -eq 1 ]; then
  [ "$1" = "--build-only" ] && BUILD_ONLY=1 || usage
elif [ $# -gt 1 ]; then
  usage
fi

KIT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=podman/_common.sh
source "$KIT/podman/_common.sh"
require_podman

echo "Building $IMAGE..."
"$PODMAN" build -t "$IMAGE" -f "$KIT/podman/Containerfile" "$KIT/podman"

if ! "$PODMAN" volume exists "$AGY_VOL"; then
  "$PODMAN" volume create "$AGY_VOL" >/dev/null
fi

if [ "$BUILD_ONLY" = 1 ]; then
  echo "Built $IMAGE and ensured volume $AGY_VOL exists."
  exit 0
fi

echo
echo "Opening a shell inside the container (persistent home volume: $AGY_VOL)."
echo "1. Install the Antigravity CLI (agy) for this user (for example into ~/.local/bin/agy)."
echo "2. Sign in with your Google account: run 'agy acp --login' (or 'agy')."
echo "   Set AI credit overages to Never in your Google AI plan settings."
echo "3. Type 'exit' when done, then check with: $KIT/podman/doctor.sh"
echo

# --network=host is used only during interactive setup so localhost OAuth callbacks work if needed;
# the runner containers themselves run with default rootless networking.
"$PODMAN" run -it --rm --network=host \
  "${PODMAN_HARDEN[@]}" \
  -v "$AGY_VOL:/home/reviewer" \
  -w /home/reviewer \
  "$IMAGE" /bin/bash -l
