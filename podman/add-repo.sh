#!/bin/bash
# Installs a rootless Podman self-hosted GitHub Actions runner for ONE repository, for the review workflow only.
#
#   podman/add-repo.sh OWNER/REPO [--workflow gemini-review.yml] [--branch main] [--label gemini] [--model MODEL]
#
# Run podman/setup.sh once first to build the image and sign in to agy inside the persistent volume.
# Each repository gets its own runner volume (prkit-runner-OWNER-REPO), a read-only job-started hook mounted at
# /hooks/job-started.sh, and a systemd --user service (or a detached container if systemd --user is unavailable).
# It asks for a registration token: on github.com open Settings > Actions > Runners > New self-hosted runner, or run
#   gh api -X POST repos/OWNER/REPO/actions/runners/registration-token --jq .token
set -euo pipefail

usage() { sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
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

KIT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=podman/_common.sh
source "$KIT/podman/_common.sh"
require_podman

if ! "$PODMAN" image exists "$IMAGE"; then
  echo "Image $IMAGE not found; building it first..."
  "$KIT/podman/setup.sh" --build-only
fi
if ! "$PODMAN" volume exists "$AGY_VOL"; then
  echo "Volume $AGY_VOL does not exist yet. Run podman/setup.sh first to install agy and sign in." >&2
  exit 1
fi

SDIR="$(state_dir "$REPO")"
VOL="$(runner_vol "$REPO")"
if [ -f "$SDIR/runner.env" ]; then
  echo "A runner for $REPO is already set up in $SDIR. Remove it first with podman/remove-repo.sh $REPO." >&2
  exit 1
fi

case "$(uname -m)" in
  x86_64|amd64) PLATFORM="linux-x64" ;;
  aarch64|arm64) PLATFORM="linux-arm64" ;;
  *) echo "Unknown Linux architecture $(uname -m)" >&2; exit 1 ;;
esac

echo "Finding the latest GitHub Actions runner for $PLATFORM..."
RELEASE="$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest)"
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
URL="https://github.com/actions/runner/releases/download/v$VERSION/$TARBALL"

"$PODMAN" volume exists "$VOL" || "$PODMAN" volume create "$VOL" >/dev/null
echo "Downloading and verifying runner v$VERSION into volume $VOL..."
"$PODMAN" run --rm "${PODMAN_HARDEN[@]}" -v "$VOL:/runner" "$IMAGE" \
  /bin/bash -euo pipefail -c '
    curl -fsSL -o "/runner/$1" "$2"
    printf "%s  /runner/%s\n" "$3" "$1" | sha256sum -c -
    tar xzf "/runner/$1" -C /runner
    rm -f "/runner/$1"
  ' _ "$TARBALL" "$URL" "$SHA"

read -r -s -p "Registration token for $REPO (input hidden): " TOKEN
echo
[ -n "$TOKEN" ] || { echo "No token given." >&2; exit 1; }

RUNNER_NAME="$(hostname -s)-$LABEL-${REPO#*/}"
printf '%s\n' "$TOKEN" | "$PODMAN" run -i --rm "${PODMAN_HARDEN[@]}" -v "$VOL:/runner" "$IMAGE" \
  /bin/bash -euo pipefail -c '
    IFS= read -r TOKEN
    exec ./config.sh --unattended --url "$1" --token "$TOKEN" --name "$2" --labels "$3" --work _work --replace
  ' _ "https://github.com/$REPO" "$RUNNER_NAME" "$LABEL"
unset TOKEN

mkdir -p "$SDIR"
chmod 700 "$DATA_DIR" "$DATA_DIR/runners" "$SDIR"
HOOK="$SDIR/hook.sh"
rm -f "$HOOK"
sed -e "s|__REPO__|$REPO|" -e "s|__WORKFLOW__|$WORKFLOW|" -e "s|__BRANCH__|$BRANCH|" \
  "$KIT/mac/job-started.sh" > "$HOOK"
# Mode 555 inside a 700 parent dir: unreadable to other host users, executable by the unprivileged
# reviewer UID inside rootless Podman, and mounted read-only at /hooks/job-started.sh.
chmod 555 "$HOOK"

printf '%s\n' "$REPO" > "$SDIR/repo"
printf 'ACTIONS_RUNNER_HOOK_JOB_STARTED=/hooks/job-started.sh\n' > "$SDIR/runner.env"
chmod 600 "$SDIR/runner.env"

"$KIT/podman/set-model.sh" "$REPO" "$MODEL" --no-restart
start_runner "$REPO"

echo
echo "Done: Podman runner '$RUNNER_NAME' for $REPO with labels self-hosted, linux, $LABEL."
if has_systemd_user; then
  echo "Managed by systemd --user unit $(unit_name "$REPO")."
  if command -v loginctl >/dev/null 2>&1; then
    linger="$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)"
    if [ "$linger" != "yes" ]; then
      echo "Tip: to keep the runner running when you log out or after reboot, enable lingering: loginctl enable-linger $USER"
    fi
  fi
fi
echo "Check it with podman/doctor.sh."
