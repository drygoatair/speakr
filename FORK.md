# About this fork

`drygoatair/speakr` is a fork of [`murtaza-nasir/speakr`](https://github.com/murtaza-nasir/speakr).
It follows upstream release by release and keeps a small set of changes on top.
This file lists those changes and how to merge upstream without losing them.
It is written for people and for AI agents; the `sync-upstream` skill
(`.claude/skills/sync-upstream/SKILL.md`) turns it into a step-by-step procedure.

## Remotes and branches

| Remote | Repository | Use |
|---|---|---|
| `origin` | `drygoatair/speakr` | The fork. `master` is released from here. |
| `upstream` | `murtaza-nasir/speakr` | Read only. Never push to it. |

```bash
git remote add upstream https://github.com/murtaza-nasir/speakr.git   # once
git fetch upstream --tags
```

`master` holds upstream's history plus the fork's commits. Upstream is brought
in with a **merge**, never a rebase, so `origin/master` is never force-pushed
and commit ids stay stable for anyone who pulled.

## What differs from upstream

Keep this table current: it is the checklist for every merge.

### 1. OpenAI-compatible transcription connector (new feature)

A generic connector for OpenAI-style audio endpoints such as OpenRouter, Groq,
LiteLLM and Opper (`TRANSCRIPTION_CONNECTOR=openai_compatible`). Its own files
cannot conflict; the places where it is hooked into upstream files can.

| File | What the fork adds |
|---|---|
| `src/services/transcription/connectors/openai_compatible.py` | The connector (new file) |
| `src/services/transcription/connectors/__init__.py` | Import and `__all__` entry |
| `src/services/transcription/registry.py` | Import, `register('openai_compatible', ...)`, and the `elif connector_name == 'openai_compatible'` branch of `_build_config_from_env` |
| `src/services/asr_config.py` | `'openai_compatible': 'openai-compatible'` in `ENV_CONNECTOR_NAMES` |
| `static/js/modules/admin/asr-models.js` | The same entry in `ENV_CONNECTOR_NAMES`, and labels for `request_format`, `hotwords_as_keyterms`, `max_file_size_mb` in `FIELD_LABELS` |
| `static/locales/*.json` (7 files) | `request_format`, `hotwords_as_keyterms`, `max_file_size_mb` under `asrFields` |
| `config/env.example` | The `openai_compatible` block in section 7 (`TRANSCRIPTION_REQUEST_FORMAT`, `TRANSCRIPTION_MAX_FILE_SIZE_MB`, `TRANSCRIPTION_HOTWORDS_AS_KEYTERMS`) and the name in the connector list; `tests/test_env_config_contract.py` fails if a variable the code reads is missing |
| `config/env.transcription.example` | The "OPENAI-COMPATIBLE ENDPOINT" block, and the name in the "Options:" list |
| `docs/getting-started/installation.md` | Entry 5 in the self-hosted connector list |
| `tests/test_openai_compatible_connector.py` | The connector's tests (new file) |
| `tests/test_transcription_connector_schema.py`, `tests/test_asr_probes.py` | The connector added to hard-coded connector lists |

Behaviour worth knowing: errors are never retried or rewritten (the user is
responsible for what their endpoint supports), and the connector is opt-in only,
never auto-detected from `TRANSCRIPTION_BASE_URL`.

### 2. Images are published to GHCR (CI)

| File | What differs |
|---|---|
| `.github/workflows/docker-publish.yml` | `REGISTRY: ghcr.io`, `IMAGE_NAME: drygoatair/speakr`, login with `github.actor` and `secrets.GITHUB_TOKEN`; no `DOCKERHUB_*` secrets |
| `config/docker-compose.example.yml`, `README.md`, `docs/**` | `image:` lines read `ghcr.io/drygoatair/speakr`; `wget`/`git clone` lines point at `drygoatair/speakr` |
| `mkdocs.yml`, `README.md` | Docker Hub badge and links replaced by the GHCR package link |
| `docs/ci-cd-setup.md` | Rewritten for GHCR and the fork's version scheme |

Not changed on purpose: references to `learnedmachine/whisperx-asr-service`
(a separate upstream image this fork does not build), links to upstream's
documentation site, issues and discussions, and the CLA workflow.

### 3. Version numbers

Upstream tags are `vX.Y.Z`. This fork's releases are `vX.Y.Z.N`: `X.Y.Z` is the
upstream release merged in, `N` counts fork releases on top of it
(`v0.11.7.1`, `v0.11.7.2`, then `v0.11.8.1` after merging upstream `v0.11.8`).
`VERSION` holds the tag. The Docker workflow refuses a release whose tag and
`VERSION` differ. See `docs/ci-cd-setup.md` for the release steps.

### 4. Files that only the fork has

`FORK.md`, `AGENTS.md`, `CLAUDE.md`, `.claude/skills/sync-upstream/SKILL.md`,
`tests/test_fork_invariants.py`. Upstream will never touch these.

## Merging upstream

1. `git fetch upstream --tags`, then `git log --oneline HEAD..upstream/master` to see what is coming.
2. Work on a branch: `git switch -c sync/vX.Y.Z`.
3. `git merge upstream/master` (or a release tag, to stop at a release).
4. Resolve conflicts with the rules below, then run the checks.
5. Fast-forward `master` to the branch, bump `VERSION`, push, publish a release.

### Conflict rules

| File | Resolution |
|---|---|
| `VERSION` | Take the upstream number, then add `.1` (a new upstream base restarts `N` at 1). |
| `README.md` | Take upstream's text; keep the fork's badge, `wget`, `image:` and Docker links. The version badge is set by `scripts/update_version.py`. |
| `.github/workflows/docker-publish.yml` | Take upstream's file, then **re-apply section 2** (registry, image name, both login steps). Keep any new upstream steps or action pins. `tests/test_fork_invariants.py` fails if Docker Hub comes back. |
| `config/docker-compose.example.yml`, `docs/**`, `mkdocs.yml` | Take upstream's text, then replace `learnedmachine/speakr` with `ghcr.io/drygoatair/speakr` and the Docker Hub links with GHCR links. Leave `whisperx-asr-service` alone. |
| `registry.py`, `connectors/__init__.py`, `asr_config.py`, `asr-models.js` | Keep **both** sides. These are lists; when upstream adds a connector, keep its entry next to `openai_compatible`. |
| `tests/test_asr_probes.py`, `tests/test_transcription_connector_schema.py` | Same: union of both connector lists. |
| `static/locales/*.json` | Keep both sets of keys; the files must stay valid JSON. |
| `config/env.example`, `config/env.transcription.example` | Keep upstream's new content and the fork's connector block; the "Options:" line lists both sets of names. |

If upstream adds its own generic OpenAI-compatible connector, compare it with
`openai_compatible.py` before merging. Prefer upstream's if it covers the same
ground, and keep the fork's only for what it lacks (the JSON request format,
keyterms, per-endpoint model filters).

### Checks before pushing

The suite needs Python 3.11 (the Dockerfile's version); 3.14 cannot build some
pinned packages.

```bash
uv venv -p 3.11 .venv-test            # outside git; ignored paths only
uv pip install -p .venv-test/bin/python -r requirements.lock -r requirements-dev.lock
.venv-test/bin/python -m pytest tests -q -n 4 --ignore=tests/e2e
```

1. `tests/test_fork_invariants.py` must pass. It guards sections 1 and 2.
2. `tests/test_openai_compatible_connector.py` and the connector schema tests must pass.
3. Known failures not caused by the fork: at `v0.11.7` and again at `v0.11.10`, 21 tests failed on a clean
   checkout in the maintainer's environment: `test_file_monitor_set_aside.py` (7),
   `test_documented_defaults.py` (5), `test_incognito_log_privacy.py` (7),
   `test_incognito_temp_dir.py` (2). Compare with a stash or a clean worktree
   before blaming a merge, and do not "fix" them as part of a sync.
4. `python scripts/update_version.py vX.Y.Z.1` updates `VERSION` and the README badge.

## Pitfalls

- **Never** `git push --tags` or `--follow-tags` after fetching upstream: it would copy upstream's tags into the fork. Push one tag by name.
- Do not push to `upstream` or open pull requests against it unless the maintainer asks.
- The `.gitignore` ignores `*.md` apart from an allow-list. A new Markdown file outside `docs/` needs a `!name.md` line, or it will silently not be committed.
- A new GHCR package is private until its visibility is switched to public once (see `docs/ci-cd-setup.md`).
