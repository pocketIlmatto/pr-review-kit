# Security

pr-review-kit runs on a self-hosted GitHub Actions runner on your own Mac. It reads a pull request through the
GitHub API, asks the Antigravity CLI (`agy`) to review it, and posts a review and a check. How it keeps pull request
text and code away from the Mac and the token is in the README, under "Why it is safe to run on your Mac".

The likeliest problems are ways around those boundaries: pull request text that gets `agy` to use a tool or read a
file, a job other than the review that the runner's guard lets through, or the GitHub token reaching `agy`.

## Reporting a vulnerability

Please report security problems privately through GitHub: on this repository's **Security** tab, choose
**Report a vulnerability**. Don't open a public issue for them.
