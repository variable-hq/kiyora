# Releasing

The commands for a release. The branch model, version rules and cut-off are in
[CONTRIBUTING.md](../../CONTRIBUTING.md#releases-and-versioning).

Commands assume `upstream` is the canonical repository `variable-hq/kiyora`;
check with `git remote -v`.

`develop` allows only squash merges. For a pull request that brings `main` into
`develop`, the owner temporarily allows merge commits in the `develop` ruleset,
merges it, then restores squash-only.

## Release

1. From a `chore/version-X.Y.Z` branch, squash-merge `chore(version): X.Y.Z`,
   which changes only `app/__init__.py`, into `develop`. Pause other merges.
2. Open the release pull request:

   ```sh
   gh pr create -R variable-hq/kiyora --base main --head develop \
     --title "chore(release): X.Y.Z"
   ```

3. Gates: green Validate and Operations, independent review, a manual ComfyUI
   smoke test and a qualified release preflight from a clean checkout of the
   cut-off:

   ```sh
   out=$(mktemp -d)
   uv build --out-dir "$out"
   .venv/bin/python -m app.release_preflight --root . \
     --wheel "$out"/*.whl --sdist "$out"/*.tar.gz --history-ref HEAD
   ```

4. Merge with a merge commit, never a squash, verify, then tag. Any new commit
   on `develop` changes the head and invalidates the gates above.

   ```sh
   git fetch upstream
   pr=<release PR number>
   head=<cut-off, full SHA>

   # Before merging: the merge result must be exactly the reviewed tree.
   test "$(git merge-tree --write-tree upstream/main "$head")" \
       = "$(git rev-parse "$head^{tree}")" &&
     gh pr merge "$pr" -R variable-hq/kiyora --merge --match-head-commit "$head"
   ```

   Then take the merge commit from the pull request, never from the tip of
   `main`:

   ```sh
   merge=$(gh pr view "$pr" -R variable-hq/kiyora \
     --json mergeCommit --jq .mergeCommit.oid)
   git fetch upstream
   test "$(git rev-parse "$merge^2")" = "$head" &&
     git diff --quiet "$head" "$merge" &&
     git tag -a vX.Y.Z "$merge" -m "Kiyora X.Y.Z" &&
     git push upstream vX.Y.Z &&
     gh release create vX.Y.Z -R variable-hq/kiyora --verify-tag \
       --title "Kiyora X.Y.Z" --generate-notes --notes-start-tag v<previous>
   ```

5. Resume merges into `develop`. No merge back from `main` is needed.

## When a check fails

**Before merging:** do not merge. `main` is unchanged. Open a pull request merging
`main` into `develop` and use a normal merge commit, which is the new cut-off.

**After merging:** the change is already on `main`, so do not tag or publish. The
installer serves that untagged state, so resolve it promptly, rolling forward
without rewriting `main`:

1. Inspect the difference with `git diff "$head" "$merge"`.
2. Open a pull request merging `main` into `develop` with a normal merge commit,
   then revert there anything that should not ship.
3. Repeat the release from step 2. The version is still unused because nothing was
   tagged.

For a hotfix, do not take the replacement from `develop`. Before merging, merge
`main` into the hotfix branch and repeat the gates. After merging, start a new
`hotfix/X.Y.Z` from `main`, correct it (or add an empty commit if the difference
is intended) and repeat the release.

## Hotfix

Branch `hotfix/X.Y.Z` from `main`, bump the patch and open a pull request into
`main`. Apply the same gates and step 4, with the hotfix head as `head`. Then
open a pull request from `main` into `develop`. If that conflicts, merge `main`
into a work branch from `develop` and open the pull request from there. Either
way, use a normal merge commit, never a squash.
