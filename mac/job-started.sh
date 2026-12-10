#!/bin/bash
# Runs before every job this runner takes (ACTIONS_RUNNER_HOOK_JOB_STARTED in the runner's .env).
# A failing hook fails the job before any of its steps run, so this runner only ever runs the review workflow,
# from the default branch, of the one repository it belongs to. Without it, any workflow in the repository that
# names this runner's labels would run on this Mac, a pull request's own workflow included.
# add-repo.sh copies this file next to the runner and fills in the three values below.
set -u
ALLOWED_REPO="__REPO__"
ALLOWED_WORKFLOW="__WORKFLOW__"
ALLOWED_BRANCH="__BRANCH__"

refuse() {
  echo "pr-review-kit: this runner refuses the job: $1" >&2
  exit 1
}

[ "${GITHUB_REPOSITORY:-}" = "$ALLOWED_REPO" ] || refuse "repository ${GITHUB_REPOSITORY:-unknown} is not $ALLOWED_REPO"
case "${GITHUB_EVENT_NAME:-}" in
  pull_request_target | workflow_dispatch) ;;
  *) refuse "event ${GITHUB_EVENT_NAME:-unknown} (only pull_request_target and workflow_dispatch)" ;;
esac
want="$ALLOWED_REPO/.github/workflows/$ALLOWED_WORKFLOW@refs/heads/$ALLOWED_BRANCH"
[ "${GITHUB_WORKFLOW_REF:-}" = "$want" ] || refuse "workflow ${GITHUB_WORKFLOW_REF:-unknown} is not $want"
exit 0
