#!/bin/bash
# Installs a self-hosted GitHub Actions runner for ONE repository, for the review workflow only.
#
#   mac/add-repo.sh OWNER/REPO [--workflow gemini-review.yml] [--branch main] [--label gemini] [--model MODEL]
#
# Run it as the reviewer user (not your own account), from a copy of this kit. GitHub gives personal accounts only
# per-repository runners, so each repository gets its own runner in ~/actions-runners/OWNER-REPO; they idle at
# about 50 MB each. It asks for a registration token: on github.com open the repository's Settings > Actions >
# Runners > New self-hosted runner and copy the token from the "Configure" step (it lasts an hour), or run
#   gh api -X POST repos/OWNER/REPO/actions/runners/registration-token --jq .token
# in your own account. The token is used once and not kept. Without --model it lists the models your login offers
# and asks which to review with (Enter keeps gemini-4-neon-high); mac/set-model.sh changes it later.
set -euo pipefail

usage() { sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] || usage
REPO="$1"; shift
WORKFLOW="gemini-review.yml"; BRANCH="main"; LABEL="gemini"; MODEL=""
while [ $# -gt 0 ]; do
  case "$1" in
    --workflow) WORKFLOW="$2"; shift 2 ;;
    --branch) BRANCH="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    --model) MODEL="$2"; shift 2 ;;
    *) usage ;;
  esac
done
[[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || { echo "OWNER/REPO, please (got '$REPO')." >&2; exit 2; }
[[ "$WORKFLOW" =~ ^[A-Za-z0-9_.-]+\.ya?ml$ ]] || { echo "--workflow: a file name in .github/workflows" >&2; exit 2; }
[[ "$BRANCH" =~ ^[A-Za-z0-9_./-]+$ ]] || { echo "--branch: a branch name" >&2; exit 2; }
[[ "$LABEL" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "--label: letters, digits, . _ -" >&2; exit 2; }

[ "$(uname -s)" = "Darwin" ] || { echo "This script sets up a runner on macOS." >&2; exit 1; }
if id -Gn | tr ' ' '\n' | grep -qx admin; then
  echo "You are an administrator ($(id -un)). Run this as the separate standard user that only has agy signed in." >&2
  exit 1
fi
KIT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$HOME/actions-runners/${REPO/\//-}"
if [ -f "$DIR/.runner" ]; then
  echo "A runner for $REPO is already set up in $DIR. Remove it first with mac/remove-repo.sh $REPO." >&2
  exit 1
fi

case "$(uname -m)" in
  arm64) PLATFORM="osx-arm64" ;;
  x86_64) PLATFORM="osx-x64" ;;
  *) echo "Unknown Mac architecture $(uname -m)" >&2; exit 1 ;;
esac

echo "Finding the latest GitHub Actions runner for $PLATFORM..."
RELEASE="$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest)"
# The checksum: the release asset's own digest, else the list in the release notes.
read -r VERSION SHA < <(printf '%s' "$RELEASE" | python3 -I -c '
import json, re, sys
r = json.load(sys.stdin)
v = r["tag_name"].lstrip("v")
name = "actions-runner-%s-%s.tar.gz" % (sys.argv[1], v)
sha = ""
for a in r.get("assets") or []:
    if a.get("name") == name and str(a.get("digest") or "").startswith("sha256:"):
        sha = a["digest"][7:]
body = r.get("body") or ""
if not sha:
    m = re.search(re.escape(name) + r"[^0-9a-f]{1,40}([0-9a-f]{64})", body)
    sha = m.group(1) if m else ""
if not sha:
    m = re.search(r"<!-- BEGIN SHA " + re.escape(sys.argv[1]) + r" -->([0-9a-f]{64})", body)
    sha = m.group(1) if m else ""
print(v, sha)
' "$PLATFORM")
[ -n "$SHA" ] || { echo "Runner $VERSION shows no checksum for $PLATFORM; stopping." >&2; exit 1; }
TARBALL="actions-runner-$PLATFORM-$VERSION.tar.gz"

mkdir -p "$DIR"
chmod 700 "$HOME/actions-runners" "$DIR"
cd "$DIR"
curl -fsSL -o "$TARBALL" "https://github.com/actions/runner/releases/download/v$VERSION/$TARBALL"
echo "$SHA  $TARBALL" | shasum -a 256 -c -
tar xzf "$TARBALL"
rm -f "$TARBALL"

read -r -s -p "Registration token for $REPO (input hidden): " TOKEN
echo
[ -n "$TOKEN" ] || { echo "No token given." >&2; exit 1; }

./config.sh --unattended --url "https://github.com/$REPO" --token "$TOKEN" \
  --name "$(hostname -s)-$LABEL-${REPO#*/}" --labels "$LABEL" --work _work --replace
unset TOKEN

# The job guard: this runner runs only the review workflow from the default branch. GitHub asks that the script
# live outside the runner's own folder.
HOOK="$HOME/actions-runners/hooks/${REPO/\//-}.sh"
mkdir -p "$(dirname "$HOOK")"
rm -f "$HOOK"
sed -e "s|__REPO__|$REPO|" -e "s|__WORKFLOW__|$WORKFLOW|" -e "s|__BRANCH__|$BRANCH|" \
  "$KIT/mac/job-started.sh" > "$HOOK"
chmod 500 "$HOOK"
grep -v '^ACTIONS_RUNNER_HOOK_JOB_STARTED=' .env 2>/dev/null > .env.new || true
echo "ACTIONS_RUNNER_HOOK_JOB_STARTED=$HOOK" >> .env.new
mv .env.new .env
"$KIT/mac/set-model.sh" "$REPO" "$MODEL" --no-restart

./svc.sh install
# GitHub's service file starts the runner in a new security session (SessionCreate), which can't reach this user's
# login keychain, where agy keeps its sign-in: every review would then say "not signed in". Take it out.
PLIST="$(cat .service 2>/dev/null || true)"
if [ -f "$PLIST" ]; then
  /usr/libexec/PlistBuddy -c "Delete :SessionCreate" "$PLIST" 2>/dev/null || true
fi
./svc.sh start
echo
echo "Done: runner for $REPO with labels self-hosted, macOS, $LABEL, running as $(id -un)."
echo "It only runs while $(id -un) is logged in (fast user switching is fine). Check it with mac/doctor.sh."
