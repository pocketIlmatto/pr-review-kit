#!/bin/bash
# Checks this Mac user is ready to review: python3, agy signed in, and the runners and their guards.
#   mac/doctor.sh [--model MODEL]
# The agy check sends one tiny prompt, which counts against the plan's quota like any other.
set -uo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
ok=0
echo "User: $(id -un)"
if id -Gn | tr ' ' '\n' | grep -qx admin; then echo "WARN: this user is an administrator; use a standard user."; ok=1; fi

if python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
  echo "OK: $(python3 --version)"
else
  echo "FAIL: python3 3.9 or newer is needed (xcode-select --install gives one)."; ok=1
fi

python3 -I "$KIT/review.py" --selftest "$@" || ok=1
if models="$(python3 -I "$KIT/review.py" --list-models 2>/dev/null)"; then
  echo "Models this login offers: $(echo $models)"
fi

shopt -s nullglob
runners=()
for d in "$HOME"/actions-runners/*/; do [ "$(basename "$d")" = hooks ] || runners+=("$d"); done
[ ${#runners[@]} -gt 0 ] || echo "No runners yet: add one with mac/add-repo.sh OWNER/REPO."
for d in "${runners[@]}"; do
  name="$(basename "$d")"
  hook="$(sed -n 's/^ACTIONS_RUNNER_HOOK_JOB_STARTED=//p' "$d/.env" 2>/dev/null)"
  if [ -n "$hook" ] && [ -x "$hook" ]; then
    guard="guard on"
  else
    guard="NO GUARD"; ok=1
  fi
  (cd "$d" && ./svc.sh status 2>/dev/null | grep -qi "started") && state="running" || { state="NOT RUNNING"; ok=1; }
  keychain="keychain ok"
  plist="$(cat "$d/.service" 2>/dev/null || true)"
  if [ -f "$plist" ] && [ "$(/usr/libexec/PlistBuddy -c "Print :SessionCreate" "$plist" 2>/dev/null)" = "true" ]; then
    keychain="NEW SESSION: agy can't reach its sign-in; run mac/add-repo.sh again or remove SessionCreate"; ok=1
  fi
  model="$(sed -n 's/^PRKIT_DEFAULT_MODEL=//p' "$d/.env" 2>/dev/null)"
  echo "Runner $name: $state, $guard, $keychain, model ${model:-gemini-4-neon-high (default)}"
done
exit $ok
