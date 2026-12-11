#!/bin/bash
# Picks the model a repository's runner reviews with, unless the repository's settings file names one.
#
#   mac/set-model.sh OWNER/REPO [MODEL]
#
# Run it as the reviewer user. With no MODEL it lists the models this Antigravity login offers (no prompt is sent)
# and asks; Enter keeps the kit's default, gemini-4-neon-high. It writes PRKIT_DEFAULT_MODEL to the runner's .env and
# restarts the runner so the next review uses it.
set -euo pipefail

usage() { sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] || usage
REPO="$1"; MODEL="${2:-}"; RESTART=1
[ "${3:-}" = "--no-restart" ] && RESTART=0
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "OWNER/REPO, please (got '$REPO')." >&2; exit 2; }
KIT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$HOME/actions-runners/${REPO/\//-}"
[ -d "$DIR" ] || { echo "No runner for $REPO in $DIR: add one with mac/add-repo.sh $REPO." >&2; exit 1; }
DEFAULT="gemini-4-neon-high"

if [ -z "$MODEL" ]; then
  echo "Asking agy which models this login offers..."
  if MODELS="$(python3 -I "$KIT/review.py" --list-models)"; then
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
    echo "Couldn't list the models (is agy signed in? mac/doctor.sh checks). Using $DEFAULT; run this again later."
    MODEL="$DEFAULT"
  fi
fi
[[ "$MODEL" =~ ^[A-Za-z0-9_.:-]+$ ]] || { echo "A model id is letters, digits and . _ : - (got '$MODEL')." >&2; exit 2; }

cd "$DIR"
grep -v '^PRKIT_DEFAULT_MODEL=' .env 2>/dev/null > .env.new || true
echo "PRKIT_DEFAULT_MODEL=$MODEL" >> .env.new
mv .env.new .env
echo "Runner for $REPO now reviews with $MODEL (a model in the repository's settings file still wins)."
if [ "$RESTART" = 1 ] && [ -f .service ]; then
  ./svc.sh stop >/dev/null 2>&1 || true
  ./svc.sh start >/dev/null && echo "Runner restarted."
fi
