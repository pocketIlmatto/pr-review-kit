#!/bin/bash
# Runs before every job this runner takes (ACTIONS_RUNNER_HOOK_JOB_STARTED in the runner's .env).
# A failing hook fails the job before any of its steps run, so this runner only ever runs the review workflow,
# from the default branch, of the one repository it belongs to. Without it, any workflow in the repository that
# names this runner's labels would run on this machine, a pull request's own workflow included.
# add-repo.sh copies this file next to the runner and fills in the three values below.
set -u
ALLOWED_REPO="__REPO__"
ALLOWED_WORKFLOW="__WORKFLOW__"
ALLOWED_BRANCH="__BRANCH__"

refuse() {
  echo "pr-review-kit: this runner refuses the job: $1" >&2
  exit 1
}

lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

want_repo="$(lower "$ALLOWED_REPO")"
[ "$(lower "${GITHUB_REPOSITORY:-}")" = "$want_repo" ] || refuse "repository ${GITHUB_REPOSITORY:-unknown} is not $ALLOWED_REPO"
case "${GITHUB_EVENT_NAME:-}" in
  pull_request_target | workflow_dispatch) ;;
  *) refuse "event ${GITHUB_EVENT_NAME:-unknown} (only pull_request_target and workflow_dispatch)" ;;
esac
# GitHub repository names are case-insensitive, while workflow paths and branch names stay case-sensitive.
want_tail="/.github/workflows/$ALLOWED_WORKFLOW@refs/heads/$ALLOWED_BRANCH"
got_ref="${GITHUB_WORKFLOW_REF:-}"
case "$got_ref" in
  *"$want_tail")
    got_repo="${got_ref%"$want_tail"}"
    [ "$(lower "$got_repo")" = "$want_repo" ] || refuse "workflow ${got_ref:-unknown} is not $ALLOWED_REPO$want_tail"
    ;;
  *)
    refuse "workflow ${got_ref:-unknown} is not $ALLOWED_REPO$want_tail"
    ;;
esac
exit 0
