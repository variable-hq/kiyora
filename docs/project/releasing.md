# Releasing

The commands for a release. The branch model, version rules and cut-off are in
[CONTRIBUTING.md](../../CONTRIBUTING.md#releases-and-versioning).

Commands assume `upstream` is the canonical repository `variable-hq/kiyora`;
check with `git remote -v`.

`develop` allows only squash merges. For a pull request that brings `main` into
`develop`, the owner temporarily allows merge commits in the `develop` ruleset,
merges it, then restores squash-only.

## Release notes

GitHub Releases is Kiyora's single canonical changelog. Do not add a
`CHANGELOG.md`, and do not require feature pull requests to update a shared
changelog. Prepare the notes once per version during the release pull request,
review them in that pull request, and publish the reviewed text to GitHub
Releases. Keep temporary inventory, note and pull-request body files outside the
repository, for example in a `mktemp -d` directory.

### Structure

Use these sections where applicable and omit empty ones. Keep entries short,
user-facing and traceable to their pull requests with `(#123)`. Group related
changes instead of listing one entry per pull request.

```markdown
# Kiyora X.Y.Z

A one- or two-sentence summary of the release.

## Highlights

- The most important user-facing outcomes (#123, #124).

## Added

- New capability (#123).

## Improved

- Change to an existing feature or workflow (#124).

## Fixed

- Corrected behaviour (#125).

## Upgrade notes

- Installation, migration, configuration or API compatibility guidance (#126).

## Known limitations

- Confirmed limitation, or `Not verified:` behaviour not yet tested on a named
  platform, profile or hardware path (#127).

## Full changelog

https://github.com/variable-hq/kiyora/compare/vPREVIOUS...vX.Y.Z
```

Replace `PREVIOUS` with the previous published version.

- **Summary** describes the release in one or two plain sentences.
- **Highlights** selects the most important user-facing changes. Keep each one
  to a headline outcome and put the details in the section below so the same
  description is not repeated across sections. Exclude routine housekeeping,
  temporary planning documents, internal review history and test-only changes.
- **Added** contains new user-visible capabilities. **Improved** contains
  changes to existing features, usability or performance. **Fixed** contains
  corrected defects.
- **Upgrade notes** appears only when users need to act: installation changes,
  data migration, configuration or environment changes, behaviour changes and
  API or CLI compatibility guidance, including renamed or still-accepted fields.
- **Known limitations** distinguishes confirmed limits from unverified behavior.
  Prefix untested platforms, profiles, hardware or paths with `Not verified:` so
  they are not read as known failures or as tested behavior.
- **Full changelog** links the comparison from the previous published tag to
  the release tag. It retains complete traceability, including the housekeeping,
  documentation and test-only pull requests left out of the curated sections.

### Automation and labels

`.github/release.yml` configures GitHub's automatically generated release notes
using the repository's existing labels: `enhancement` maps to **Added**,
`bug` and `accessibility` map to **Fixed**, and `documentation` maps to
**Documentation**. A final `"*"` catch-all keeps every unlabelled pull request in
the inventory, and no labels are excluded globally.

No current pull requests or issues use labels; merged pull requests are
identified by Conventional Commit title prefixes instead. Automatic category
grouping is therefore ineffective today, and generated notes are a raw flat
inventory. Write the curated notes manually from verified pull requests. Do not
make labels mandatory or add contributor steps; if existing labels begin to be
applied, the configuration groups them without changing this workflow. The
configuration affects only explicit note generation, not publication from the
reviewed notes file. Any proposal to add labels is separate from this runbook
and requires owner authorization.

### Workflow

1. **Identify the previous published tag and intended cut-off.** The cut-off is
   the squash commit of the `chore(version): X.Y.Z` pull request into `develop`.
   Record its full SHA as `head`.

   ```sh
   git fetch upstream --tags --prune
   prev=$(gh release list -R variable-hq/kiyora \
     --exclude-drafts --exclude-pre-releases --limit 1 \
     --json tagName --jq '.[0].tagName')
   head=<cut-off, full SHA>
   git merge-base --is-ancestor "$prev^{commit}" "$head"
   ```

2. **Generate the merged pull-request inventory and reconcile the release
   scope.** GitHub generates the raw inventory through the cut-off; `git log`
   cross-checks the squash commits. Use a full SHA for `target_commitish`.

   ```sh
   scratch=$(mktemp -d)
   gh api repos/variable-hq/kiyora/releases/generate-notes \
     -f tag_name="vX.Y.Z" \
     -f previous_tag_name="$prev" \
     -f target_commitish="$head" \
     --jq .body > "$scratch/inventory.md"
   git log --format='%H %s' "$prev..$head"
   ```

   Compare the inventory with the git log and the release pull request's
   included and held-back lists. Verify each described pull request's actual
   behavior from its diff and discussion before writing a note. Keep
   housekeeping, planning documents, internal review history and test-only
   changes out of the curated sections, but keep them in the comparison link.
   If the inventory includes work outside the intended scope, resolve the scope
   before tagging.

3. **Write the curated notes.** Create `"$scratch/notes.md"` using the template
   above. Give every user-facing change one entry with its pull-request
   references, put installation, migration and compatibility guidance in
   **Upgrade notes**, and distinguish confirmed limitations from behavior marked
   `Not verified:`. Include the full comparison URL.

4. **Review the notes in the release pull request.** Include the proposed notes
   verbatim in the release pull request body under `## Proposed release notes`
   alongside the cut-off, included pull requests and anything held back. Review
   and edit them there; the release pull request is the reviewable draft and
   release record. Do not commit the notes or a historical changelog.

5. **Sync the approved notes back into the temporary file before tagging.**
   Review edits in the pull request body do not update the local draft. With
   `pr` set to the release pull request number, fetch the final body, copy the
   approved release-note section from it into `"$notes"` to replace the draft,
   and compare the saved text with the reviewed section in the pull request
   before tagging.

   ```sh
   gh pr view "$pr" -R variable-hq/kiyora --json body --jq .body \
     > "$scratch/pr-body-final.md"
   ```

   Read `"$notes"` against `"$scratch/pr-body-final.md"` and confirm the two
   notes texts match and contain no release-record text. A manual check is
   sufficient. If the cut-off changes, regenerate the inventory and notes from
   the new cut-off by restarting at step 2.

6. **Publish the approved notes with the verified annotated tag.** Follow
   [Release](#release) step 6, passing the synced `"$notes"` file through
   `--notes-file`. Do not pass `--generate-notes` when publishing: combining it
   with `--notes-file` prepends the curated text to a second generated
   pull-request list underneath it. The synced file must be the complete
   release body.

7. **Verify the published release and comparison link.** Confirm the release is
   published, its `name` is `Kiyora X.Y.Z`, its body matches the reviewed notes
   with no duplicate generated list, and the comparison from `$prev` resolves.

   ```sh
   gh release view vX.Y.Z -R variable-hq/kiyora \
     --json name,url,tagName,isDraft,isPrerelease,body
   gh api "repos/variable-hq/kiyora/compare/$prev...vX.Y.Z" --jq .status
   ```

   The comparison status is `ahead` when the previous tag is an ancestor of the
   release. The full changelog URL is
   `https://github.com/variable-hq/kiyora/compare/$prev...vX.Y.Z`.

## Release

1. From a `chore/version-X.Y.Z` branch, squash-merge `chore(version): X.Y.Z`,
   which changes only `app/__init__.py`, into `develop`. Pause other merges and
   record the squash commit as the cut-off (`head`) for the release notes.
2. Generate the raw inventory and draft the curated notes using steps 1–3 of
   the [release-note workflow](#workflow). Keep `notes` and the release
   pull-request body in temporary files outside the repository.
3. Write the cut-off, included and held-back pull requests, and the proposed
   release notes under `## Proposed release notes` to
   `$scratch/release-pr.md`, then open the release pull request with them in its
   body. Review the notes there during the gates.

   ```sh
   gh pr create -R variable-hq/kiyora --base main --head develop \
     --title "chore(release): X.Y.Z" --body-file "$scratch/release-pr.md"
   ```

4. Gates: green Validate and Operations, independent review, a manual ComfyUI
   smoke test and a qualified release preflight from a clean checkout of the
   cut-off:

   ```sh
   out=$(mktemp -d)
   uv build --out-dir "$out"
   .venv/bin/python -m app.release_preflight --root . \
     --wheel "$out"/*.whl --sdist "$out"/*.tar.gz --history-ref HEAD
   ```

5. Sync the final approved notes from the release pull request body back into
   `"$notes"` and compare them with the reviewed text before merging or tagging,
   as described in step 5 of the [release-note workflow](#workflow). Any new
   commit on `develop` changes the head and invalidates the gates above; if the
   cut-off changes, restart at step 2 so the inventory and notes are refreshed.

   ```sh
   git fetch upstream
   pr=<release PR number>
   head=<cut-off, full SHA>
   notes="$scratch/notes.md"
   ```

6. Merge with a merge commit, never a squash, verify, then tag and publish with
   the synced notes file.

   ```sh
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
       --title "Kiyora X.Y.Z" --notes-file "$notes"
   ```

   Verify the published release and comparison link as described in step 7 of
   the [release-note workflow](#workflow).

7. Resume merges into `develop`. No merge back from `main` is needed.

## When a check fails

**Before merging:** do not merge. `main` is unchanged. Open a pull request merging
`main` into `develop` and use a normal merge commit, which is the new cut-off.

**After merging:** the change is already on `main`, so do not tag or publish. The
installer serves that untagged state, so resolve it promptly, rolling forward
without rewriting `main`:

1. Inspect the difference with `git diff "$head" "$merge"`.
2. Open a pull request merging `main` into `develop` with a normal merge commit,
   then revert there anything that should not ship.
3. After that pull request lands, record its merge commit as the replacement
   `head`, then restart at Release step 2 to regenerate the inventory and notes
   from the previous tag through the replacement cut-off before drafting the
   replacement release pull request. The version is still unused because nothing
   was tagged.

For a hotfix, do not take the replacement from `develop`. Before merging, merge
`main` into the hotfix branch and repeat the gates. After merging, start a new
`hotfix/X.Y.Z` from `main`, correct it (or add an empty commit if the difference
is intended) and repeat the release.

## Hotfix

Branch `hotfix/X.Y.Z` from `main`, bump the patch and open a pull request into
`main`. Apply the same gates, release-note preparation and step 6 publication,
with the hotfix head as `head` and the previous published tag as `prev`. Prepare
and review the hotfix notes in the hotfix pull request, then sync them back into
the temporary file before tagging. Then open a pull request from `main` into
`develop`. If that conflicts, merge `main` into a work branch from `develop` and
open the pull request from there. Either way, use a normal merge commit, never a
squash.
