#!/bin/bash
# Picks the model a repository's Podman runner reviews with, unless the repository's settings file names one.
#
#   podman/set-model.sh OWNER/REPO [MODEL]
#
# With no MODEL it lists the models this Antigravity login offers (no prompt is sent) and asks; Enter keeps the
# kit's default, gemini-4-neon-high. It writes PRKIT_DEFAULT_MODEL to the runner's env file and restarts the runner.
set -euo pipefail

usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] || usage
REPO="$1"; MODEL="${2:-}"; RESTART=1
[ "${3:-}" = "--no-restart" ] && RESTART=0
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "OWNER/REPO, please (got '$REPO')." >&2; exit 2; }

KIT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=podman/_common.sh
source "$KIT/podman/_common.sh"
require_podman

SDIR="$(state_dir "$REPO")"
[ -f "$SDIR/runner.env" ] || { echo "No Podman runner for $REPO in $SDIR: add one with podman/add-repo.sh $REPO." >&2; exit 1; }
DEFAULT="gemini-4-neon-high"
RO="$(selinux_ro)"

if [ -z "$MODEL" ]; then
  echo "Asking agy which models this login offers..."
  if MODELS="$("$PODMAN" run --rm "${PODMAN_HARDEN[@]}" -v "$AGY_VOL:/home/reviewer" -v "$KIT:/kit:$RO" "$IMAGE" python3 -I /kit/review.py --list-models)"; then
    i=0
    while IFS= read -r m; do
      i=$((i + 1)); echo "  $i) $m$([ "$m" = "$DEFAULT" ] && echo "  (default)")"
    done <<< "$MODELS"
    read -r -p "Model for $REPO (number or id, Enter for $DEFAULT): " ANSWER
    if [ -z "$ANSWER" ]; then
      MODEL="$DEFAULT"
    elif [[ "$ANSWER" =~ ^[0-9]+$ ]]; then
      MODEL="$(sed -n "${ANSWER}p" <<< "$MODELS")"
      [ -n "$MODEL" ] || { echo "No model number $ANSWER." >&2; exit 2; }
    else
      MODEL="$ANSWER"
      grep -qxF "$MODEL" <<< "$MODELS" || { echo "This login has no model $MODEL." >&2; exit 2; }
    fi
  else
    echo "Couldn't list the models (is agy signed in? podman/doctor.sh checks). Using $DEFAULT; run this again later."
    MODEL="$DEFAULT"
  fi
fi
[[ "$MODEL" =~ ^[A-Za-z0-9_.:-]+$ ]] || { echo "A model id is letters, digits and . _ : - (got '$MODEL')." >&2; exit 2; }

grep -v '^PRKIT_DEFAULT_MODEL=' "$SDIR/runner.env" 2>/dev/null > "$SDIR/runner.env.new" || true
echo "PRKIT_DEFAULT_MODEL=$MODEL" >> "$SDIR/runner.env.new"
chmod 600 "$SDIR/runner.env.new"
mv "$SDIR/runner.env.new" "$SDIR/runner.env"
echo "Runner for $REPO now reviews with $MODEL (a model in the repository's settings file still wins)."
if [ "$RESTART" = 1 ]; then
  start_runner "$REPO"
  echo "Runner restarted."
fi
