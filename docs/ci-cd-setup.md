# CI/CD Setup for Speakr

This fork publishes its Docker images to the GitHub Container Registry
(`ghcr.io`) with GitHub Actions. No third-party account or secret is needed:
the workflow logs in with the `GITHUB_TOKEN` that GitHub gives every run.

## How publishing works

The workflow is [`.github/workflows/docker-publish.yml`](https://github.com/drygoatair/speakr/blob/master/.github/workflows/docker-publish.yml).
It runs when a GitHub Release is **published**, and can also be started by hand
from the Actions tab ("Run workflow").

1. **Version check.** The `VERSION` file must equal the release tag, or nothing is built.
2. **Smoke test.** The lite image is built for amd64 and opened in a browser test. A failure stops the run before anything is pushed.
3. **Build and push.** Two multi-architecture (amd64, arm64) images are pushed to `ghcr.io/drygoatair/speakr`:

| Image | Tags |
|---|---|
| Full (with PyTorch, about 4.4 GB) | `X.Y.Z.N`, `latest`, `sha-<commit>` |
| Lite (without PyTorch, about 725 MB) | `X.Y.Z.N-lite`, `lite`, `sha-<commit>-lite` |

A manual run pushes `latest`, `lite` and the commit tags, but no version tag.

## Version numbers

Upstream releases are `vX.Y.Z`. To keep this fork's tags from clashing with
them, a fork release adds a fourth number: `vX.Y.Z.N`, where `X.Y.Z` is the
upstream release the fork is based on and `N` counts fork releases on top of it.

| Tag | Meaning |
|---|---|
| `v0.11.7.1` | First fork release on top of upstream `v0.11.7` |
| `v0.11.7.2` | Second fork release on the same base |
| `v0.11.8.1` | First fork release after merging upstream `v0.11.8` |

Tags sort correctly between upstream's: `v0.11.7` < `v0.11.7.1` < `v0.11.8`.

## One-time setup

1. **Enable Actions.** GitHub disables workflows on a fork until you allow them: open the **Actions** tab of `drygoatair/speakr` and choose "I understand my workflows, go ahead and enable them".
2. **Check the token's rights.** Under **Settings > Actions > General > Workflow permissions**, "Read repository contents and packages permissions" is enough: each build job asks for `packages: write` itself.
3. **Make the package public** after the first successful push. A new package is private. Open it from the repository's **Packages** section, then **Package settings > Change visibility > Public**. Until then only you can pull it.

## Publishing a release

```bash
python scripts/update_version.py v0.11.7.1   # writes VERSION and the README badge, offers to tag
git add VERSION README.md
git commit -m "Release v0.11.7.1"
git push
```

Then create the release at **Releases > Draft a new release**, choose or create
the tag `v0.11.7.1` on `master`, and press **Publish release**. Follow the run
in the Actions tab. The full image takes the longest, because PyTorch is built
for two architectures.

## Using the images

```yaml
services:
  app:
    image: ghcr.io/drygoatair/speakr:latest   # or :lite, or a version such as :0.11.7.1
    container_name: speakr
    restart: unless-stopped
    ports:
      - "8899:8899"
    volumes:
      - ./uploads:/data/uploads
      - ./instance:/data/instance
    env_file:
      - .env
```

```bash
docker pull ghcr.io/drygoatair/speakr:latest
```

To roll back, pin the previous version tag, for example `ghcr.io/drygoatair/speakr:0.11.7.1`.

## Keeping the fork in sync

See [`FORK.md`](https://github.com/drygoatair/speakr/blob/master/FORK.md) in the
repository root for what this fork changes and how to merge upstream releases.
