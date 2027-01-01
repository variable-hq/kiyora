# Contributing

By submitting a contribution (a pull request, patch or issue attachment) you
agree that it is licensed under the [Apache License 2.0](LICENSE), the same
licence as the project, and that you have the right to submit it.

Before opening a pull request, run checks proportionate to what you changed.
Use the Python environment available to you; the commands here assume the repo
`.venv`.

- **Minimum:** lint and the nearest tests covering the files and behaviour you
  changed.
- **Recommended:** the fast tier
  (`.venv/bin/pytest -q -n auto -m critical`), plus the full
  `.venv/bin/pytest -q` when touching setup, launcher or packaging.

For shared configuration, dependency or cross-cutting changes, use the fast
tier or rely on CI. CI runs the required suites.

- **`main`** is the latest release and the default branch.
- **`develop`** is the next release. Open pull requests here. Each one is
  squashed into a single commit, using the PR title.
- **Releases** merge `develop` into `main` with a normal merge commit.

In the canonical repository `main` and `develop` are protected: changes arrive by
pull request, and deletion and non-fast-forward updates are blocked. Unless
branch rules also enforce review and required status checks, treat pull-request
review, independent review and fresh green required CI as the default manual
merge gates; exceptions follow [Exceptions](#exceptions). Push work branches to
a fork. `main` changes only through a release or hotfix pull request (see
[Releases and versioning](#releases-and-versioning)). This protection does not
apply to a fork.

## Tests

Tests should be proportionate: enough to catch a real regression in the behaviour you
changed, no more. CI is lean on purpose, so the required check stays well under a
minute, and the suite should stay that way as it grows.

- **Match the test to the risk.** A small change to well-covered logic needs a small
  test, or none if an existing one already fails without it. Reserve heavier tests for
  core paths and for failures that are costly or hard to notice.
- **Use the cheapest layer that catches the failure:** a unit test first, then an
  in-process API test with a temp database. Anything that needs a subprocess, an
  installed wheel or the launcher is slower and belongs outside the fast tier. Live
  ComfyUI, GPUs, models and paid backends are not CI: run them by hand and say so.
- **Test what a caller can observe.** Name the test after the behaviour, and extend or
  parametrize an existing test before adding another.
- **Keep tests fast and independent.** Wait on conditions rather than sleeping, use no
  network or real models, and share no state, because the fast tier runs in parallel.
- **Remove a test only when something cheaper provably covers it,** and replace it
  before deleting it.

CI has a required **Validate** job (lint, the `critical` tests, a build) and a
conditional **Operations** job for install, launch and packaging. Which paths trigger
which is described in `scripts/ci_applicability.py`, and the fast tier in
`tests/critical_modules.py`.

## Working guidelines

Defaults that keep checks and reviews proportionate. They are recommendations,
not gates: to depart from one, say why in one line.

- **Turn an escaped defect into a check.** A defect found outside CI gets a check
  that would have caught it, or a line on why none can.
- **Treat an intermittent test failure as a bug or a test enhancement.** Find the
  cause or make the test deterministic instead of rerunning until green, and say
  whether the failure was reproduced or inferred.
- **Size a fix to its finding.** Make the smallest change that closes it, and say
  what it reopens and at what cost.
- **Keep code and PRs free of internal process.** Internal conventions, process
  references, historical artefacts, and internal names or subjects belong only
  in the docs meant for them or where an explicit requirement calls for them,
  never in code, comments or PR descriptions.
- **Update docs with the change.** A change updates the documents it makes false
  in the same pull request.
- **Keep changes small and focused.** Keep the frontend vanilla JS/CSS with no
  build step.

## Branches and commits

- Create work branches from `develop`, named with a prefix: `feat/`, `fix/`,
  `docs/`, `test/`, `refactor/` or `chore/`. Kira workspace branches use
  `kira/<session>`.
- Rebase onto `develop` before opening a pull request.
- `git push --force-with-lease` is allowed on work branches; amending commits
  for hygiene before review is fine. Never force-push `main` or `develop` in the
  canonical repository.
- Review fixes are pushed as new commits on top, never squashed into the commit
  they fix, so re-review compares against a known commit.
- Commit messages use:

  ```
  <type>(<scope>): <concise summary>
  ```

  `type` is lowercase: `feat` (new functionality), `fix` (correcting existing
  behaviour), `docs` (documentation or convention changes), `test` (test-only
  changes), `refactor` (behaviour-preserving restructuring) or `chore`
  (non-content maintenance). `(scope)` is optional: the sub-tree or area the
  change lives in, such as `studio` or `kira`; omit it for repo-wide changes.
  Use a lowercase scope and an imperative summary; a longer explanation goes in
  the body. Write commit messages and PR text in an impersonal, imperative
  voice, with no personal pronouns.

## Pull requests

Open pull requests against `develop` using the
[pull request template](.github/pull_request_template.md):

- **Goal:** why the change exists.
- **Done when:** the observable result that shows the change works.
- **Scope:** what the PR changes and what it deliberately leaves out.
- **Validation:** the local checks that ran and their results.
- **Notes:** optional supporting context, screenshots or documents.

The title follows the commit message format. Keep the description current with
the change. Review checks the change against its outline. Each PR should have one
primary intention or outcome; related tests, docs or refactors that directly
support it belong in the same PR. If work grows beyond the PR's stated original
intention or outcome, consider moving that additional scope to its own pull
request; if it needs to stay, provide the reason it needs to be in the same PR.

## Validation evidence

- Before opening a PR, run lint and the tests for the code you changed, or any
  narrower check the changed path needs. Running more is fine.
- Report what actually ran with one of these states: `passed`, `failed`,
  `blocked` (with its cause), `skipped` (with the reason), `reused` (naming the
  source and SHA) or `not run`. Never present an earlier result as a new run.
  CI results are read from the PR's checks, not copied into the description.
- Evidence stays valid until a relevant code, dependency, configuration,
  command or environment change invalidates it; when unsure, rerun the affected
  check. A review-fix commit reruns the checks whose inputs it changed,
  including dependents' suites, and the finding's closure check. A rebase is
  checked through its resulting diff and the checks whose inputs it changed.

## Review

Changes reach `develop` and `main` through a pull request with independent review
and fresh green required CI by default; exceptions follow
[Exceptions](#exceptions).
Independent review must come from outside the authoring session.

- **Severity:** a **Blocking** finding names a concrete failure and must be
  fixed or explicitly waived by the owner before merge. A **Minor** finding
  names a concrete issue and should be fixed; if left unaddressed, a comment
  must explain why. A **Nit** is advisory and does not need to be fixed, but a
  comment must still explain why it is left unaddressed. A correctness or
  robustness defect is never relabelled Nit to avoid the gate.
- **Acceptance criteria:** every finding includes concise, explicit acceptance
  criteria — the observable result that shows the finding is addressed.
- **Repeated findings:** when a finding remains open after an attempt to fix
  it or a related symptom reappears, look for the explicit root cause rather
  than patching symptoms again, or propose another mechanism — the reviewer may
  suggest one too. State what the approach addresses and what it leaves open.
- **Dispositions:** fixed, waived and deferred are distinct. Only the owner
  waives or defers a finding, recording why; a deferral links a follow-up issue
  or item. A comment on an unaddressed Minor or Nit finding records why it is
  left as is.
- **Code hygiene and design:** review the change and its immediate dependencies
  for clarity, cohesion, duplication, dead code, unnecessary abstraction and
  consistency with existing patterns. A finding names a concrete issue in the
  change, not unrelated cleanup or a style choice tooling already settles.
- **Review comments:** a review names the reviewed head, states a verdict
  (`Review passed.`, `Changes required.` or `Clarification requested.`), lists
  findings with their severity and acceptance criteria, and lists validation
  run for them. A re-review covers the diff since the reviewed head and the
  closure conditions of open findings; unaffected evidence carries forward.

## Merging

Required CI is the default objective baseline for a merge. Merge through a pull
request once review is complete and required CI is green on the merge result,
unless an exception under [Exceptions](#exceptions) applies. Before merging,
reread the PR head and its base branch and confirm the required checks ran on
that merge result or a recorded exception applies:

- If the PR head changed, obtain fresh CI on the new head.
- If the base branch advanced while the PR head stayed the same, old green checks
  may predate the new base and are not sufficient unless a recorded exception
  applies; update the branch and obtain fresh CI on the new merge result, or
  use an enforced equivalent such as a merge queue. A release pull request is up
  to date when the merge result has the same tree as its head; the release merge
  commits that only `main` carries do not count.
- A missing, red, stale or superseded required result is accepted only through
  a recorded exception with the stated reason.

When branch rules do not enforce these gates, the merger is responsible for
checking them; GitHub's ability to merge and a stale green check are not
sufficient.

## Releases and versioning

`main` holds released code. Work merges into `develop` and reaches `main` only
through a release pull request from `develop`, or a `hotfix/X.Y.Z` pull request
from a branch cut from `main`. There are no release branches.

| Bump | When |
|---|---|
| Patch `x.y.Z` | Fixes only |
| Minor `x.Y.0` | Any new feature |
| Major `X.0.0` | Breaking change to data, API or install |

- Versions are plain `X.Y.Z`, without suffixes, and are written only in
  `app/__init__.py`. Tags are annotated `vX.Y.Z` and are never moved or deleted;
  a bad release gets a new patch.
- **Titles:** the version bump into `develop` is `chore(version): X.Y.Z`, from a
  `chore/version-X.Y.Z` branch. The release pull request into `main` is
  `chore(release): X.Y.Z`.
- **Cut-off:** the squash commit of the `chore(version): X.Y.Z` pull request into
  `develop`. The version changes only in that pull request, or in a hotfix.
- **Pause:** nothing else merges into `develop` from the cut-off until the release
  is tagged, because the release pull request follows the branch. A fix needed in
  between is an ordinary pull request whose squash commit becomes the new cut-off,
  and the release gates are repeated.
- **Release record:** the release pull request states the cut-off commit, the pull
  requests included and anything held back, and carries the proposed user-facing
  release notes for review. GitHub Releases is the single canonical changelog:
  there is no `CHANGELOG.md` and individual feature pull requests do not update a
  shared changelog. Release notes follow the standard structure and review flow
  in [docs/project/releasing.md](docs/project/releasing.md#release-notes);
  publish the reviewed text to GitHub Releases.

The gates, release-note workflow and commands are in
[docs/project/releasing.md](docs/project/releasing.md).

## Exceptions

Exceptions require explicit approval from outside the authoring session, citing
the reason explicitly and recording it with any follow-up in the PR. The owner
may approve any exception. A reviewer may approve exceptions to other rules; the
pull-request path to canonical `main` and `develop`, independent review, required
CI, and waiving or deferring findings require owner approval.
