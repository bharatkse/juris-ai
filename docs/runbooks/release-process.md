# Release process

How Juris-AI container images are built, released and verified. The model
is **build once, promote**: every image is built exactly once, on `develop`,
as a release candidate. A release doesn't build anything. It takes the
candidate you validated and adds release tags to the **same image** (same
digest, same signature, same SBOM).

Everything runs in GitHub Actions; nobody pushes images or tags by hand.

- Workflow: [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)
- The only image build: [`.github/workflows/publish-image.yaml`](../../.github/workflows/publish-image.yaml)
- Scripts it runs (all runnable locally): [`.github/scripts/`](../../.github/scripts/)
- Image: `ghcr.io/bharatkse/juris-ai`
- Short checklist for cutting a release, and recovering a bad tag:
  [`docs/RELEASING.md`](../RELEASING.md)

> **Temporarily disabled (JA-100).** Every job below that builds, tags or
> releases runs only while the repo variable `ENABLE_RELEASE_PIPELINE` is
> `true`; merges to `develop` and `main` currently publish nothing.
> Re-enable with `gh variable set ENABLE_RELEASE_PIPELINE --body true`.
> Details: [docs/guides/development.md, "Release pipeline"](../guides/development.md#release-pipeline).

## At a glance

| Event | What happens | Image tags |
|---|---|---|
| Merge to `develop` | CI gates + smoke/e2e tests → build → scan → push → sign → SBOM attestation → rc git tag + **pre-release** GitHub Release | `X.Y.Z-rc.N` (if a release is pending), `develop`, `sha-<7>` |
| Validate | You pull `:develop` or `:X.Y.Z-rc.N` and test it. No pipeline step. | |
| **Cut Release** (manual) | Checks the version files and, for a patch, the patch gate; opens the release PR: `release/cut-vX.Y.Z` (at `develop`'s HEAD) → `main`. `force_minor` releases a pending patch as the next minor. Merges nothing. | none |
| Merge the release PR into `main` | CI gates → verify and **re-scan** the candidate → **retag** it → git tag + GitHub Release → sync PR to `develop`. **No build.** | `X.Y.Z`, `X.Y`, `X` (from 1.0), `latest` added to the candidate's digest |
| PR into `develop` | CI gates on every push. Build + scan dry run only with the `run-image-scan` label | none |
| PR from `develop` into `main` | CI gates on every push. With the `run-image-scan` label, the promotion checks as a dry run: which rc and digest would ship, that its signature verifies, and that it still passes the image scan | none |

Nothing is published unless **all** CI gates pass: actionlint, code quality
(pre-commit + ruff), type check (mypy), backend unit tests, and coverage
config validation. On a merge to `develop`, the smoke and e2e suites (real
Postgres and Redis) must pass too. On a PR into `develop` only e2e runs, and
not when only documentation, `clients/` or `.claude/` changed. The image scan is an additional gate on
the build.

## 1. Develop: build once, as a release candidate

```
merge PR -> develop
     |
  CI gates  +  smoke/e2e tests (real Postgres + Redis)
     |
  rc-version:   next-rc.sh -> X.Y.Z-rc.N (or none: nothing releasable yet)
     |
  publish-image: build -> Trivy gate -> push -> cosign sign
                 -> SPDX SBOM -> cosign attest (SBOM)
     |
  rc-tag:       annotated git tag vX.Y.Z-rc.N on this commit,
                recording the digest that was pushed
                + a pre-release GitHub Release for it
```

This is the only image build in the whole process. A running develop build
is never cancelled by a newer merge, so it can't stop between pushing an
image and tagging it, and rc numbers stay in order. If several merges land
while one build runs, GitHub keeps only the newest waiting run: the commits
in between aren't built on their own, and the newest one becomes the next
rc.

### Smoke and e2e tests on develop

Merges to `develop` run `services/juris-api/tests/smoke` and `services/juris-api/tests/e2e`; PRs into
`develop` run only the e2e suite
([`integration-tests.yaml`](../../.github/workflows/integration-tests.yaml))
against service containers matching the local stack: `pgvector/pgvector:pg16`
with the restricted app role created by the same SQL as
`docker/dependencies/init/postgres`, and `redis:7-alpine`. LLM and outbound
MCP calls are mocked by the tests. They start alongside the other gates and
take roughly 10–15 minutes.

A PR that only touches `docs/`, `services/juris-api/docs/`, `clients/` or
`.claude/` skips e2e; the merge always runs everything. The check to look at on
a PR is `e2e-gate`: it always runs, and passes only if e2e passed or was rightly
skipped ([`e2e_gate.py`](../../.github/scripts/e2e_gate.py)).

The smoke tests are **not** run on PRs. So a PR can pass
its own checks and still break them after merging. When that happens the
develop run fails (a red "Smoke + E2E Tests" job on the `develop` commit,
with the failing tests in its summary; GitHub emails whoever merged), **no
release candidate is built** for that commit, and so the commit can't be
released (promotion needs an rc). Fix forward on `develop`; the next green
merge produces the next rc.

### Release candidate numbers

[python-semantic-release](https://python-semantic-release.readthedocs.io/)
(config: `[tool.semantic_release]` in `services/juris-api/pyproject.toml`) reads the
Conventional Commits since the last release and decides **whether a release
is pending, and its version**:

| Commits since the last release | Next version (while on 0.x) | From 1.0 |
|---|---|---|
| only `docs:`, `chore:`, `refactor:`, `test:`, `ci:`, ... | none (no rc) | none |
| at least one `fix:` or `perf:` | patch, `0.1.0 -> 0.1.1` | patch |
| at least one `feat:` | minor, `0.1.1 -> 0.2.0` | minor |
| a breaking change (`feat!:` / `BREAKING CHANGE:`) | minor (stays on 0.x) | major |

The rc number is then **one more than the highest existing rc of that
version**, on every develop build
([`next-rc.sh`](../../.github/scripts/next-rc.sh)). So each develop build of a
pending release is its own candidate, docs-only merges included. For
example:

| Merged to develop | Build | rc |
|---|---|---|
| `fix: ...` (first change after v0.1.0) | 1 | `0.1.1-rc.1` |
| `docs: ...` | 2 | `0.1.1-rc.2` |
| `feat: ...` | 3 | `0.2.0-rc.1` (version moves up, rc restarts) |
| `fix: ...` | 4 | `0.2.0-rc.2` |

(semantic-release on its own only moves to a new rc for releasable commits.
That would leave a docs-only build with no rc, and then the image at the tip
of `develop`, the one that gets released, would never have been a
candidate.)

Squash-merge titles are what count, so PR titles must follow
`type(scope): summary`, with one of the types above. The **PR Title** check
([`pr-title.yaml`](../../.github/workflows/pr-title.yaml)) enforces this on
every PR into `develop`, including title edits, so a title semantic-release
can't read is caught before merge. Moving to 1.0 is a deliberate decision, not
something a commit triggers. The first release is `v0.1.0`, the version
already in `pyproject.toml`.

### Patch releases: the patch gate and `force_minor`

A **patch** release (`X.Y.Z`, `Z > 0`) ships fixes only. The patch gate
([`patch-gate.sh`](../../.github/scripts/patch-gate.sh)) diffs the release
against the previous release of the same `X.Y` line and refuses it if any of
these changed; they must ship in a new **minor**:

- dependencies: any `poetry.lock`, `uv.lock`, `requirements*.txt`, or
  `package-lock.json` (beyond its own root `version` fields, which every
  release bumps)
- database migrations: `.../migrations/versions/`
- Docker base images: a `FROM` line, or an `ARG *_IMAGE` default, in any
  `Dockerfile`

It runs in **Cut Release** and again in the **promotion** on `main`. A minor
or major release, an rc, or any non-`X.Y.Z` version skips it.

semantic-release picks patch vs. minor from the commit types, so a
`fix(deps): ...` produces a patch the gate refuses. Then re-run **Cut
Release** with **`force_minor: true`**: it releases the pending patch as the
next minor (last release `0.2.0` → `0.3.0`, never higher), and names the
release branch after it (`release/cut-v0.3.0`). The image is still the rc
built for that commit (e.g. `0.2.1-rc.3`); only the version differs.
Promotion accepts a branch version only if it is the rc's own version or
that forced minor, and the release job runs `semantic-release version
--minor`, checked to produce the same version. `force_minor` has no effect
when the release is already a minor or major.

```bash
.github/scripts/patch-gate.sh 0.2.1 origin/develop        # base: highest v0.2.N below 0.2.1
.github/scripts/patch-gate.sh 0.2.1 origin/develop v0.2.0 # or name the base
```

### The version files

`[project].version` in `services/juris-api/pyproject.toml` is the source of
truth; `clients/web/package.json` and the two root `version` fields of
`clients/web/package-lock.json` carry copies.
[`bump_version.py`](../../.github/scripts/bump_version.py) sets them all
(`bump_version.py X.Y.Z [--dry-run]`) and checks they agree
(`--check [--expect X.Y.Z]`). CI's **Version Consistency** job runs the
check on every run, and it gates image publishing and promotion.
`packages/rag` keeps its own version: `services/juris-api/poetry.lock` records
it, so changing it needs `poetry lock`, which neither semantic-release nor the
sync PR can run.

These files move to a new version only **after** the release, through the
sync PR (section 4). So Cut Release and the promotion both require the
commit being released to hold the **last** release's version in every file;
a sync PR left unmerged stops the next release until it is merged.

The backend reports its version from the `APP_VERSION` environment variable,
else from `pyproject.toml` (`src/config/version.py`); `OTEL_APP_VERSION`
follows it. The image sets `APP_VERSION` to the exact build
(`X.Y.Z-rc.N`, or `develop-<sha7>` with no release pending), so a promoted
release reports the rc it was built as, e.g. `0.2.0-rc.13` for `v0.2.0`.

Each candidate also gets a **pre-release GitHub Release** (`vX.Y.Z-rc.N`),
so candidates are visible on the Releases page. Compared with a real
release:

| | rc pre-release (merge to `develop`) | release (merge to `main`) |
|---|---|---|
| Marked | **Pre-release**, never "Latest" | **Latest** |
| Notes | short: source commit, image tag and digest, link to this doc | header from `.github/release-body.md`, the changelog section, the image, then GitHub's PR list since the previous release, grouped by label |
| Attachments | none (the image's SBOM is attached to the image itself) | the signed SBOM, `juris-ai-X.Y.Z.spdx.json` |
| Git tag | annotated `vX.Y.Z-rc.N`, records the digest | `vX.Y.Z` on the same develop commit |
| Sync PR to `develop` | no | yes |

GitHub's generated notes on a real release always start from the previous
**full** release, not the last rc, so the PR list covers the whole release.
They're grouped by label (Breaking changes, Features, Fixes, Documentation,
Chores; [`.github/release.yml`](../../.github/release.yml)), and leave out
Dependabot PRs and PRs labelled `ignore-for-release`. The **PR Labels**
workflow ([`pr-labels.yaml`](../../.github/workflows/pr-labels.yaml)) sets
the category label on every PR into `develop` from its Conventional Commit
title, and moves it when the title is edited. PRs from forks aren't
labelled (read-only token); label them by hand.
Like the release job, the rc step is safe to re-run: an existing tag on the
same commit is kept (a tag on a different commit stops the job) and an
existing pre-release is left as it is. One consequence of a pre-release per
develop build: anyone watching the repo's releases gets a notification for
each candidate.

## 2. Validate

Pull and test the candidate:

```bash
docker pull ghcr.io/bharatkse/juris-ai:0.2.0-rc.2
```

What gets released is whatever is at the tip of `develop` when you merge
the release PR. If something else lands on `develop` after you validated,
it becomes a new rc; the release PR tells you which rc it will ship (next
section).

## 3. Cut the release (manual)

When a candidate is good to ship, run **Actions → Cut Release → Run
workflow** ([`cut-release.yaml`](../../.github/workflows/cut-release.yaml)),
from any branch. It:

1. works out what merging would release for `develop`'s HEAD, using the
   same resolution promotion runs (so the version is the rc's, e.g.
   `0.2.0-rc.3` → **v0.2.0**);
2. creates the branch **`release/cut-vX.Y.Z`** at `develop`'s HEAD (no new
   commits, so nothing needs signing);
3. opens a PR from it into `main`, describing the version, rc, source
   commit and image digest.

It **never merges**. Someone reviews the PR, its checks run like any PR's,
and a person merges it; that merge is the release (next section).

The optional **version** input is a check, not an override: leave it empty
to release whatever is pending, or enter the version you expect (e.g.
`0.2.0`) and the run fails if `develop`'s HEAD would release something else.
The version is decided by the rc being promoted and can't be chosen
separately, with one exception: **`force_minor`** turns a pending patch into
the next minor (see "Patch releases" above). The version input is checked
against the forced version then.

It refuses, with a message saying why, when:

| Situation | Message |
|---|---|
| A PR into `main` is already open | finish or close it first; one release at a time |
| `develop`'s HEAD is already released, or already on `main` | nothing new to ship |
| Only `docs:`/`chore:`/... since the last release | nothing releasable |
| A release is pending but `develop`'s HEAD has no rc yet | its develop build hasn't finished (or failed); wait and re-run |
| The version input doesn't match | shows the version that would be released |
| `develop`'s version files don't hold the last release, or disagree | merge the last release's sync PR first (or fix them with `bump_version.py`) |
| A patch changes dependencies, migrations or base images | lists the files; re-run with `force_minor: true` |

A leftover `release/cut-vX.Y.Z` branch from a closed PR is reset to
`develop`'s HEAD and reused.

**Checks on the release PR.** GitHub doesn't start other workflows for a
PR opened with the workflow's own `GITHUB_TOKEN`. With a
**`RELEASE_PR_TOKEN`** secret (a GitHub App or fine-grained token with
contents + pull-requests write), the PR's checks start normally. Without
it, the run's summary says so: **close and reopen the PR once** to start
them. Nothing is skipped either way: the PR's head is the develop commit,
which already carries its develop CI results, and the `main` merge runs
every gate again before promoting.

Opening a PR from `develop` itself into `main` by hand still works;
**Cut Release** only saves the steps and adds the guards above.

## 4. Release: promote by retag (merge the release PR into `main`)

Add the **`run-image-scan`** label to the release PR to run its
`Promote Release Candidate` job as a dry run: it shows exactly what
merging will release, for example *"Merging this releases v0.2.0 =
v0.2.0-rc.2 built from `<sha>`, digest `sha256:...`"*, and fails if that
can't be done safely. Merge with **Create a merge commit**.

```
merge release PR -> main
     |
  CI gates
     |
  promote:  find the develop commit (the PR's head)
            check main's tree == that commit's tree
            resolve-release.sh: its rc tag -> version + recorded digest
                                (or the forced minor its branch names)
            version files hold the last release; patch gate
            promote-image.sh:   verify -> re-scan by digest
                                -> crane tag X.Y.Z, X.Y, X, latest
     |
  release:  git tag vX.Y.Z (on the develop commit) + GitHub Release
            sync PR -> develop (CHANGELOG.md + every version file)
```

What the promotion checks before tagging anything (any failure stops it):

1. **The source.** The commit being released is the head of the merged
   release PR (`develop`, or a `release/cut-v*` branch cut from it). It
   must be a commit on `develop`: only develop commits have release
   candidates, so a commit pushed straight to a `release/cut-v*` branch is
   refused (make the change on `develop` and cut again). And `main` must
   now have exactly that commit's tree, so the image, built from that
   commit, matches `main`'s source. (If `main` ever gets a commit that
   isn't on `develop`, promotion refuses; fix on `develop` and release
   again.)
2. **The candidate.** That commit has an rc git tag (its develop build
   finished and published). The release version is the rc without the
   suffix, cross-checked against semantic-release. No rc and nothing
   releasable means nothing is released; no rc but a release pending means
   the build hasn't finished (wait, then re-run the job). A
   `release/cut-vX.Y.Z` branch must name that version or, from Cut Release
   with `force_minor`, its forced minor; any other version is refused.
   Then the version files must hold the last release, and a patch must pass
   the patch gate (section 1).
3. **The digest.** The digest recorded in the rc git tag is what
   `:X.Y.Z-rc.N` resolves to in GHCR now. Two independent records must
   agree, so a moved image tag can't slip a different image in.
4. **The image.** Its `org.opencontainers.image.revision` label is the
   commit being released, and its signature and SBOM attestation verify:
   made by `publish-image.yaml` on `develop`, for that exact commit.
5. **A fresh scan.** The candidate is pulled by digest onto the runner and
   scanned again with the same gate as the build (`trivy-gate.sh`: no
   fixable HIGH/CRITICAL). The candidate may be days old; if a fixable
   vulnerability has been disclosed since it was built, the release is
   refused (merge the fix to `develop`, which builds a new rc) and the
   findings appear in the job summary. If the scan itself can't run (Trivy
   or database error), the release is refused too, reported as a scan
   error rather than a vulnerability. Nothing is rebuilt or pushed: the pull
   only feeds the scanner.

Then `crane tag` adds `X.Y.Z`, `X.Y`, `X` (from 1.0) and `latest` to that
digest. `crane tag` stores the **identical manifest bytes** under the new
tag, so the digest is unchanged and so is everything attached to it. The
promotion re-checks each new tag's digest and verifies the signature
through `:X.Y.Z` afterwards. (`:sha-<7>` is the develop commit's tag the
image already had.)

**Re-scanned, but not rebuilt or re-signed.** cosign stores signatures
and attestations against the digest (`sha256-<digest>.sig` / `.att` in the
same repository), not against tags, so a new tag on the same digest is
covered by the existing signature. The re-scan reads the image; it never
changes it.

### Why the version and changelog arrive on `develop` as a PR

`main` and `develop` both require signed commits, so the workflow can't
push a "bump version" commit. Instead:

1. semantic-release updates `pyproject.toml` (and `clients/web/package.json`,
   its `version_variables`) and regenerates `CHANGELOG.md` in the runner's
   workspace only (`--no-commit --no-tag --no-push`; `--minor` for a forced
   minor). rc tags are deleted **in that workspace only** first, so the
   changelog lists releases rather than every candidate.
2. The tag `vX.Y.Z` is created on the develop commit that was promoted: it
   is the image's exact source, the merge makes it reachable from `main`,
   and semantic-release on `develop` needs to see it to start the next
   version.
3. A branch `release/sync-vX.Y.Z` is created from `develop` with one commit,
   made through GitHub's `createCommitOnBranch` API (signed by GitHub),
   changing only the version lines in `develop`'s own version files
   (`bump_version.py`: `pyproject.toml`, `clients/web/package.json` and
   `package-lock.json`) and replacing `CHANGELOG.md`.
4. A PR `chore(release): sync vX.Y.Z to develop` is opened. Merge it like
   any other PR; it contains no code. (This needs "Allow GitHub Actions to
   create and approve pull requests" enabled in the repo's Actions
   settings.)

## Image scanning

Every build is scanned with Trivy **before** anything is pushed, and every
release candidate is scanned **again** at promotion, with the same gate
([`trivy-gate.sh`](../../.github/scripts/trivy-gate.sh)):

- **Blocks:** HIGH or CRITICAL vulnerabilities that have a fixed version.
- **Doesn't block:** findings with no upstream fix yet. They're still listed
  in the Security tab and start blocking automatically once a fix is
  released.
- **Debian packages:** the runtime stage runs `apt-get upgrade`, and the
  scan build uses `pull: true` with `no-cache-filters: runtime`, so every
  build ships the current Debian security updates even when the
  `python:3.11-slim` tag lags them. The builder stage stays cached. A HIGH
  OS-package finding with a fix therefore clears itself on the next build
  once Debian publishes the fix; no ignore entry is needed.
- **Suppressions:** `.trivyignore.yaml` at the repo root is honoured if it
  exists. There is none today. Only add an entry for a finding that has a
  fix you deliberately can't take yet, scoped to the exact package version,
  with a reason and an `expired_at` no more than 90 days out.

Results: the `Publish Image` job summary (blocking findings), **Security →
Code scanning**, category `trivy-image` (all HIGH/CRITICAL findings, from
the build), and the `Promote Release Candidate` job summary for the re-scan.

`trivy-gate.sh` exits 0 when the gate passes, 1 for gating findings, and 2
when the scan itself failed, so a broken scan is never mistaken for a pass
or reported as a vulnerability.

Locally (needs Docker):

```bash
# --pull / --no-cache-filter runtime match CI: fresh base, fresh apt upgrade
docker build --pull --no-cache-filter runtime -f docker/server/Dockerfile -t juris-ai-scan:local server
.github/scripts/trivy-gate.sh juris-ai-scan:local trivy-results   # exit 1 = gate fails
```

## Verifying an image

Images are signed with [cosign](https://docs.sigstore.dev/) using
**keyless** signing: the signature is tied to the GitHub Actions workflow
run that built the image (via GitHub's OIDC token) and recorded in
Sigstore's public transparency log. There are no keys to manage.

Every image, **including releases**, was built and signed by the develop
build, so the identity to check is always `publish-image.yaml` on
`refs/heads/develop`. Prefer verifying and deploying by **digest** (on the
GitHub Release page and in the job summaries); tags can move.

```bash
cosign verify ghcr.io/bharatkse/juris-ai@sha256:<digest> \
  --certificate-identity "https://github.com/bharatkse/juris-ai/.github/workflows/publish-image.yaml@refs/heads/develop" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com"
```

To also pin it to the commit it was built from (for a release, the commit
the `vX.Y.Z` tag points at):

```bash
  --certificate-github-workflow-sha "$(git rev-list -n 1 v0.2.0)"
```

Verifying through a tag works too (`ghcr.io/bharatkse/juris-ai:0.2.0`);
cosign resolves it to the digest first. A successful check prints the
verified payload; anything else (including "no matching signatures") means
don't deploy that image.

## Finding the SBOM

Every image carries:

- A **signed SPDX SBOM attestation** (cosign), which proves the SBOM came
  from the build:

  ```bash
  cosign verify-attestation ghcr.io/bharatkse/juris-ai@sha256:<digest> \
    --type spdxjson \
    --certificate-identity "https://github.com/bharatkse/juris-ai/.github/workflows/publish-image.yaml@refs/heads/develop" \
    --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
    | jq -r .payload | base64 -d | jq .predicate > sbom.spdx.json
  ```

- **Buildx SBOM and build provenance** attestations:

  ```bash
  docker buildx imagetools inspect ghcr.io/bharatkse/juris-ai:<tag> --format '{{ json .SBOM }}'
  docker buildx imagetools inspect ghcr.io/bharatkse/juris-ai:<tag> --format '{{ json .Provenance }}'
  ```

Releases also have **`juris-ai-X.Y.Z.spdx.json`** attached to the GitHub
Release (Assets). It is extracted from the signed attestation above during
promotion, so it is exactly the SBOM that was signed.

## Testing without publishing

PRs get the fast CI gates (actionlint, code quality, type check, unit
tests, coverage config) on every push, and **no image work by default**.
The image dry run (about 20 minutes for a build) runs only when you ask for
it with the **`run-image-scan`** label:

| PR | Image dry run? |
|---|---|
| Any PR without the label (draft or ready, any push) | no, only the fast gates |
| `run-image-scan` label added | yes |
| Every push while the label is on | yes |
| Label on, but only the title/body edited or another label added | no |
| Label removed | no, from the next push on |
| PR into any branch other than `develop` / `main` | no, even with the label |

What the dry run does, by target:

- **PR into `develop`:** builds and scans the image exactly as the merge
  will, pushing nothing.
- **PR from `develop` into `main`:** runs the promotion checks. It names the
  rc, version and digest that merging would release, verifies the
  candidate's signature and re-scans it, without tagging anything. Worth
  running before a release merge.

None of this is what protects a release. **Every merge to `develop` builds
and scans the image in full** before anything is published, and **every
merge to `main` runs the promotion checks** (including the re-scan) before
anything is tagged, label or not. The PR dry run only tells you earlier.

Create the label once under Issues → Labels.

- **Manual run:** Actions → CI → Run workflow, pick a branch, leave
  **dry_run** ticked. On `develop` (or any branch) it builds and scans; on
  `main` it re-checks the latest release merge. Unticking `dry_run` only
  publishes on `develop` (same as a merge there); releases only happen by
  merging. GitHub offers Run workflow only for workflows on the default
  branch (`main`), so this is available after the first release that
  includes it.

  ```bash
  gh workflow run ci.yml --ref develop -f dry_run=true
  ```

- **The next rc, locally** (full history needed):

  ```bash
  pip install python-semantic-release==10.7.0
  git checkout develop && .github/scripts/next-rc.sh     # empty = nothing pending
  ```

  It resets a local `develop` branch to your current HEAD, so run it with
  `develop` checked out.

## Known limitations

- **A manual dry run on `main` can't see a forced minor.** Actions → CI →
  Run workflow on `main` checks the latest release merge without knowing its
  branch, so a forced-minor release is checked as the patch its rc was built
  as. A real merge (push to `main`) reads the branch from the merged PR.

- **CI does not run on the version-sync PR.** GitHub doesn't trigger
  workflows for events created by `GITHUB_TOKEN`. If `develop` requires
  status checks, merge it as an administrator, or close and reopen it to
  trigger CI. It only changes `CHANGELOG.md` and the version line.
- **If the `GitHub Release` job fails**, fix the cause and use **Re-run
  failed jobs** on that run. Nothing needs deleting first: the job checks
  what an earlier attempt already did and only does the rest.
  - The tag and GitHub Release are created only if missing (an existing
    tag gets its Release; an existing Release is left alone). A `vX.Y.Z`
    tag on a different commit than the one being promoted stops the job.
  - `CHANGELOG.md` is regenerated from the tags, so it's available even
    when the release already exists.
  - The sync PR is skipped if one is already open or merged, or if
    `develop` already has the version and changelog. Otherwise the bot's
    `release/sync-vX.Y.Z` branch is reset to current `develop` (a leftover
    from a failed attempt would otherwise conflict) and the PR is opened.

  The usual cause of a failed sync PR: **Settings → Actions → General →
  "Allow GitHub Actions to create and approve pull requests"** is off. The
  step's log then ends with "GitHub Actions is not permitted to create or
  approve pull requests".
- **rc git tags accumulate** on `develop` (one per develop build of a
  pending release). They're what gives each candidate its number and
  records its digest; don't delete them.
- The image is `linux/amd64` only.
