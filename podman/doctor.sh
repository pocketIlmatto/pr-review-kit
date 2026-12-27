#!/bin/bash
# Checks this Linux host's rootless Podman setup is ready to review: podman, image, agy signed in, and each runner.
#   podman/doctor.sh [--model MODEL]
# The agy check sends one tiny prompt, which counts against the plan's quota like any other.
set -uo pipefail

KIT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=podman/_common.sh
source "$KIT/podman/_common.sh"

ok=0
if ! command -v "$PODMAN" >/dev/null 2>&1; then
  echo "FAIL: podman is not installed (or not on PATH)."
  exit 1
fi
echo "OK: $("$PODMAN" --version)"

if ! "$PODMAN" image exists "$IMAGE"; then
  echo "FAIL: image $IMAGE is not built yet. Run podman/setup.sh."
  exit 1
fi
if ! "$PODMAN" volume exists "$AGY_VOL"; then
  echo "FAIL: volume $AGY_VOL does not exist yet. Run podman/setup.sh."
  exit 1
fi

RO="$(selinux_ro)"
"$PODMAN" run --rm "${PODMAN_HARDEN[@]}" \
  -v "$AGY_VOL:/home/reviewer" \
  -v "$KIT:/kit:$RO" \
  "$IMAGE" python3 -I /kit/review.py --selftest "$@" || ok=1

if models="$("$PODMAN" run --rm "${PODMAN_HARDEN[@]}" \
  -v "$AGY_VOL:/home/reviewer" \
  -v "$KIT:/kit:$RO" \
  "$IMAGE" python3 -I /kit/review.py --list-models 2>/dev/null)"; then
  echo "Models this login offers: $(echo $models)"
fi

shopt -s nullglob
runners=()
for d in "$DATA_DIR"/runners/*/; do runners+=("$d"); done
[ ${#runners[@]} -gt 0 ] || echo "No Podman runners yet: add one with podman/add-repo.sh OWNER/REPO."
for d in "${runners[@]}"; do
  slug="$(basename "$d")"
  repo="$(cat "$d/repo" 2>/dev/null || echo "$slug")"
  name="prkit-runner-$slug"
  hook_env="$(sed -n 's/^ACTIONS_RUNNER_HOOK_JOB_STARTED=//p' "$d/runner.env" 2>/dev/null)"
  if [ "$hook_env" = "/hooks/job-started.sh" ] && [ -x "$d/hook.sh" ]; then
    guard="guard on"
  else
    guard="NO GUARD"; ok=1
  fi
  if [ "$("$PODMAN" inspect -f '{{.State.Running}}' "$name" 2>/dev/null || true)" = "true" ]; then
    state="running"
  else
    state="NOT RUNNING"; ok=1
  fi
  model="$(sed -n 's/^PRKIT_DEFAULT_MODEL=//p' "$d/runner.env" 2>/dev/null)"
  echo "Runner $repo ($name): $state, $guard, model ${model:-gemini-4-neon-high (default)}"
done
exit $ok
