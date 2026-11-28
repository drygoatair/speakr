---
name: sync-upstream
description: Merge a new upstream release (murtaza-nasir/speakr) into this fork without losing the fork's changes (OpenAI-compatible transcription connector, GHCR image publishing), then prepare a fork release. Use when asked to sync, update or merge from upstream, or to release the fork.
---

# Sync this fork with upstream

`FORK.md` in the repository root is the source of truth: it lists every fork
change and the conflict rule for each file. Read it first, then follow these
steps. Stop and ask the user before anything that cannot be undone: pushing,
publishing a release, force operations.

## 1. Prepare

1. `git status` must be clean. If not, ask what to do with the changes.
2. Make sure the `upstream` remote exists (`git remote -v`); if not, `git remote add upstream https://github.com/murtaza-nasir/speakr.git`.
3. `git fetch upstream --tags`.
4. `git log --oneline HEAD..upstream/master`. If empty, report "already up to date" and stop.
5. Tell the user the newest upstream tag (`git describe --tags --abbrev=0 upstream/master`) and how many commits are coming, and which fork-owned files upstream changed: `git diff --stat HEAD...upstream/master -- .github/workflows/docker-publish.yml src/services/transcription config/docker-compose.example.yml config/env.transcription.example`.

## 2. Merge on a branch

1. `git switch -c sync/<upstream tag>`.
2. `git merge upstream/master` (a merge, never a rebase; `master` is never force-pushed).
3. Resolve every conflict with the table in `FORK.md` ("Conflict rules"). For list-like files (registry, connector lists, locales) keep both sides.
4. Files that merged without conflict can still have lost fork changes. Go through section 1 and 2 of `FORK.md` and confirm each entry is still present.
5. Search for upstream image names that came back: `grep -rn "learnedmachine/speakr\|DOCKERHUB\|hub.docker.com/r/learnedmachine/speakr" --exclude-dir=.git .` Replace any hit that is not `whisperx-asr-service`.

## 3. Verify

1. Python 3.11 environment (see "Checks before pushing" in `FORK.md`).
2. `pytest tests/test_fork_invariants.py tests/test_openai_compatible_connector.py tests/test_transcription_connector_schema.py tests/test_asr_probes.py -q` must pass.
3. Run the whole unit suite: `pytest tests -q -n 4 --ignore=tests/e2e`. The 21 failures listed in `FORK.md` are known; any other failure came from the merge or from upstream, so compare against `upstream/master` in a clean worktree (`git worktree add`) to tell which.
4. If upstream added or changed a connector, read its diff against `openai_compatible.py` for shared helpers that changed signature (`probe_result_from_response`, `ProbeResult`, `ConnectorSpecifications`, `summarize_error_body`).

## 4. Release (only when the user asks for it)

1. Fast-forward `master` to the sync branch and `python scripts/update_version.py v<upstream version>.1`. The new base restarts the fourth number at 1.
2. Commit `VERSION` and the README badge as "Release v<version>".
3. Ask the user before `git push`. Push the branch, never all tags.
4. Tell the user to publish a GitHub Release with that tag; the workflow builds both images. Do not create the release yourself unless asked.

## Reporting

End with: the upstream range merged, the files that conflicted and how each was
resolved, test results with the known failures separated out, and anything in
`FORK.md` that no longer matches reality (update `FORK.md` in the same change).
