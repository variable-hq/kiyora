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

`main` in the canonical repository is protected against deletion and
non-fast-forward updates. Unless branch rules also enforce pull-request review
and required status checks, treat them as manual merge gates: changes reach
`main` only through a pull request with independent review and fresh green
required CI as the defaults. Independent review and required CI exceptions
follow the owner-only procedure in [Exceptions](#exceptions); the pull-request
requirement is not waivable. Do not push directly to `main`, and never
force-push `main`, in the canonical repository. Open pull requests against
`main` and push work branches to a fork. This protection does not apply to a
fork.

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

- Create work branches from `main`, named with a prefix: `feat/`, `fix/`,
  `docs/`, `test/`, `refactor/` or `chore/`. Kira workspace branches use
  `kira/<session>`.
- Rebase onto `main` before opening a pull request.
- `git push --force-with-lease` is allowed on work branches; amending commits
  for hygiene before review is fine. Never force-push `main` in the canonical
  repository.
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

Open pull requests against `main` using the
[pull request template](.github/pull_request_template.md):

- **Goal:** why the change exists.
- **Done when:** the observable result that shows the change works.
- **Scope:** what the PR changes and what it deliberately leaves out.
- **Validation:** the local checks that ran and their results.
- **Notes:** optional supporting context, screenshots or documents.

Keep the description current with the change. Review checks the change against
its outline. Each PR should have one primary intention or outcome; related
tests, docs or refactors that directly support it belong in the same PR. If
work grows beyond the PR's stated original intention or outcome, consider
moving that additional scope to its own pull request; if it needs to stay,
provide the reason it needs to be in the same PR.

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

Changes reach `main` only through a pull request; this requirement is not
waivable. Independent review must come from outside the authoring session, and
only the owner may waive it under [Exceptions](#exceptions). Required CI is the
default baseline; its exception is also owner-only and follows Exceptions.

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

Required CI is the default objective baseline for a merge. Once review is
complete or its owner-approved exception is recorded, merge through a pull
request; direct pushes to canonical `main` are not waivable. Before merging,
reread the PR head and `main` and confirm that the required checks ran on that
merge result or that an owner-approved CI exception is recorded under
[Exceptions](#exceptions):

- If the PR head changed, obtain fresh CI on the new head.
- If `main` advanced while the PR head stayed the same, old green checks may
  predate the new base and are not sufficient without a recorded exception;
  update the branch and obtain fresh CI on the new merge result, or use an
  enforced equivalent such as a merge queue.
- A missing, red, stale or superseded required result is accepted only through
  an owner-approved exception with the stated reason recorded in the PR.

When branch rules do not enforce these gates, the merger is responsible for
checking them; GitHub's ability to merge and a stale green check are not
sufficient.

## Exceptions

An exception requires explicit approval from outside the authoring session and
a stated reason, recorded in the PR with any follow-up. The owner may approve
exceptions to any waivable rule, including independent review and required CI;
a reviewer may approve exceptions to other rules. Exceptions never waive the
requirement that changes to canonical `main` go through a pull request.
Owner-only waivers and deferrals of findings remain owner decisions.
