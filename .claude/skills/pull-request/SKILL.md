---
name: pull-request
description: Open a GitHub pull request for Fireteam Link whose body follows .github/pull_request_template.md. Use whenever the user asks to open, create, raise, or submit a PR, or to ship or hand off finished work for review.
---

# Open a pull request

Every pull request in this repo must follow `.github/pull_request_template.md`.
Read that file fresh each time; it is the source of truth for the PR structure, and this skill only explains how to fill it in.

## 1. Check the branch

- Run `git status` and `git branch --show-current`.
- Never open a PR from `main`.
  If the work is on `main`, create a branch first, named `<type>/<short-kebab-summary>`, where `<type>` is one of `feat`, `fix`, `refactor`, `docs`, `perf`, or `ci`.
  Example: `feat/dashboard-alert-feed`.
- If there are uncommitted changes, commit only the ones that belong to this PR.
  Ask the user about anything unrelated instead of including it.

## 2. Run the checks

For every component the diff touches, run the build, lint, format, type-check, and test commands listed in that component's `CLAUDE.md` (`firmware/`, `commandpost/`, `dashboard/`).
Use `git diff --name-only origin/main...HEAD` to see which components changed.
If a check fails, fix it or tell the user before opening the PR; do not open a PR with failing checks unless the user explicitly agrees.

## 3. Write the PR body

Copy the template's headings in their original order and fill in every section:

- **Overview / Type of Change:** tick (`- [x]`) every box that applies and leave the others unticked.
  Do not delete options.
- **Description:** what changed and why, in a few sentences.
  If the PR completes a milestone in `docs/plan.md`, name it here and tick it in `docs/plan.md` within the same PR.
- **Changes Made:** key files or modules and any design decisions.
  Link decision records in `docs/decisions/` when they exist.
- **Screenshots / Visuals:** required for visible dashboard changes (before and after).
  Otherwise keep the heading and write `N/A`.
- **How to Test:** numbered, copy-pasteable steps using the commands from the component `CLAUDE.md`, plus hardware steps when firmware behavior changed, and the expected result of each step.
- **Checklist:** tick only items that are actually true for this PR.
  For any item left unticked, add a short reason after it.

Do not add, remove, or rename sections.
Remove the template's placeholder instructions (for example "Provide a concise summary...") once the section is filled in.

## 4. Open the PR

1. Push the branch: `git push -u origin <branch>`.
2. Write the body to a temporary file outside the repo.
3. Create the PR against `main`:

   ```
   gh pr create --base main --head <branch> --title "<imperative summary>" --body-file <body-file>
   ```

   Keep the title short and imperative, for example `Add alert feed to dashboard`.
4. Give the user the PR URL and the CI status from `gh pr checks <number>`.
