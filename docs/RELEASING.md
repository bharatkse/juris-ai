# Releasing

A checklist. How and why it works, and every check the pipeline makes:
[`docs/runbooks/release-process.md`](runbooks/release-process.md).

Nobody tags, builds or publishes by hand. Every merge to `develop` builds a
release candidate (`vX.Y.Z-rc.N`, a pre-release); a release promotes one
candidate, unchanged, to `vX.Y.Z`. The version comes from the Conventional
Commit titles merged since the last release: `feat` → minor, `fix`/`perf` →
patch, while on 0.x a breaking change → minor.

## Cut a release

1. **The pipeline is on.** `gh variable list` shows
   `ENABLE_RELEASE_PIPELINE true`. (Off while JA-100 is open; see
   [development.md, "Release pipeline"](guides/development.md#release-pipeline).)
2. **`develop` is green and its HEAD has an rc.** The latest `develop` run
   of **CI** passed (including Smoke + E2E), and the Releases page shows the
   pre-release `vX.Y.Z-rc.N` for that commit.
3. **The last release's sync PR is merged** (`chore(release): sync vA.B.C to
   develop`). Cut Release refuses otherwise.
4. **Validate the candidate**: `docker pull ghcr.io/bharatkse/juris-ai:X.Y.Z-rc.N`
   and test it.
5. **Run Cut Release**: Actions → Cut Release → Run workflow. Optionally put
   the expected version in *version* (a check, not an override).
   - It opens the PR `release: vX.Y.Z` from `release/cut-vX.Y.Z` into
     `main`. With the default token, close and reopen the PR once so its
     checks start.
   - **Patch refused?** The patch gate lists the dependency, migration or
     base-image files that changed. Re-run Cut Release with
     **`force_minor: true`** to ship it as the next minor.
6. **Optional dry run**: add the `run-image-scan` label to the release PR.
   Its *Promote Release Candidate* summary says exactly what merging
   releases (version, rc, digest) and re-scans the image.
7. **Merge with "Create a merge commit"** (not squash, not rebase).
8. **Watch the `main` run** of **CI**: *Promote Release Candidate*, then
   *GitHub Release*.
9. **Verify the release**:
   - Releases page: `vX.Y.Z` is **Latest**, and its notes have the header,
     the changelog section, the image digest and the grouped PR list.
     `juris-ai-X.Y.Z.spdx.json` is attached.
   - `crane digest ghcr.io/bharatkse/juris-ai:X.Y.Z` and `:latest` both
     equal the digest in the notes.
   - The signature verifies: the `cosign verify` command in the runbook,
     "Verifying an image".
10. **Merge the sync PR** `chore(release): sync vX.Y.Z to develop` (version
    files and `CHANGELOG.md`; no code). Close and reopen it once if its
    checks didn't start.

## Patch or minor?

You don't choose: commit types decide, and Cut Release shows the result.
Two cases need a hand:

- **A fix that also bumps a dependency, adds a migration or changes a base
  image**: semantic-release calls it a patch; the patch gate refuses it. Cut
  with `force_minor: true`.
- **Nothing releasable** (only `docs`, `chore`, `test`, ...): Cut Release
  says so. Merge a `fix`/`feat` first; there's no way to release without one.

## Recovering a bad tag

Never reuse a version number that anyone may have pulled. The **release
tags** ruleset (Settings → Rules → Rulesets) blocks deleting or moving any
`v*` tag, with no bypass. The steps below that delete a tag need it switched
off for the minute it takes, and back on after:

```bash
id=$(gh api repos/bharatkse/juris-ai/rulesets --jq '.[] | select(.name == "release tags") | .id')
gh api -X PUT "repos/bharatkse/juris-ai/rulesets/${id}" -f enforcement=disabled
# ... delete the tag ...
gh api -X PUT "repos/bharatkse/juris-ai/rulesets/${id}" -f enforcement=active
```

### A bad release candidate (`vX.Y.Z-rc.N`)

The usual case: the candidate's code is broken.

- **Keep the tag.** It holds the image digest, and later rc numbers count
  from it. Nothing promotes an old rc: Cut Release always takes `develop`'s
  HEAD.
- **Fix forward:** merge the fix to `develop`; its build is the next rc.
- **Pre-release:** leave it, or edit its notes to say not to use it
  (`gh release edit vX.Y.Z-rc.N --notes "Broken: ..."`).
- **Image tag** `:X.Y.Z-rc.N`: leave it. It's immutable history, and the
  next rc has its own tag.

Rare: an rc tag on the wrong commit, or recording the wrong digest. Nothing
releases it (promotion re-checks the digest against the registry, and the
commit against the image's revision label). Delete the pre-release and the
tag, then re-run that develop run's **Tag Release Candidate** job (the job's
re-run button), which recreates both from the run's own image digest:

```bash
gh release delete vX.Y.Z-rc.N --yes
git push origin :refs/tags/vX.Y.Z-rc.N
```

### The release job failed partway

Use **Re-run failed jobs** on the `main` run. Don't delete anything: the job
creates only the tag, Release and sync PR that are missing, and refuses if
`vX.Y.Z` exists on another commit.

### A bad release (`vX.Y.Z`) that's out

Released, and the code is broken. Don't delete or move it:

1. **Fix forward**: merge the fix to `develop` and cut the next release
   (`vX.Y.Z+1`, or a minor).
2. **Until then**, if `:latest` must not point at the bad build, point it
   back at the previous release's digest (from that Release's notes). Use
   `crane tag`, which adds a tag to an existing digest:

   ```bash
   crane tag ghcr.io/bharatkse/juris-ai@sha256:<previous-digest> latest
   ```

   Never `crane delete` a release tag: that deletes the **manifest**, so the
   digest disappears along with its rc tag, signature and SBOM.
3. Edit the bad Release's notes to say it's withdrawn and what replaces it.
   Mark the previous Release **Latest** if you moved `:latest`:
   `gh release edit vPREVIOUS --latest`.

### A `vX.Y.Z` tag that shouldn't exist

For example, pushed by hand, or on the wrong commit, before any image or
Release used it. Only delete it if nobody can have pulled it:

```bash
gh release delete vX.Y.Z --yes              # if a Release was created
git push origin :refs/tags/vX.Y.Z           # ruleset switched off (above)
git tag -d vX.Y.Z                           # your local copy
```

If the promotion already added `:X.Y.Z`, `:X.Y` and `:latest` to an image,
treat it as a bad release that's out (above) instead: the image tags can't
be removed without deleting the digest. If the sync PR was opened, close it
and delete `release/sync-vX.Y.Z`. Then cut the release again.
