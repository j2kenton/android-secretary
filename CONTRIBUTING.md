# Contributing to Android Secretary

Thanks for taking an interest. This is a personal open-source project, so small, focused changes are the easiest to review and merge.

## Getting started

See SETUP.md for the on-device Termux setup. Personal configuration lives in git-ignored local files; use the example files as a starting point and never commit your real ones.

## Before opening a pull request

- Run the test suite with `python -m unittest discover -s tests` (in Termux, or with Termux's Python), as described in the README.

- Keep the change scoped to one thing, and explain the why in the PR description.
- Match the existing code style rather than reformatting unrelated code.
- Never commit secrets, tokens, API keys or personal data. If a change needs configuration, add a placeholder to the example config instead.
- For UI changes, check keyboard navigation and screen reader behaviour; accessibility is a first-class concern in this project.

## Reporting bugs and ideas

Use the issue templates. For security issues, please follow SECURITY.md if present, or report privately rather than opening a public issue.
