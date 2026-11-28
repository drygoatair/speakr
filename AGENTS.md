# Instructions for AI agents

This repository is a fork of `murtaza-nasir/speakr` that tracks upstream and
carries a few changes of its own (an OpenAI-compatible transcription connector
and publishing of Docker images to GHCR).

- Read [`FORK.md`](FORK.md) before merging from upstream, touching `.github/workflows/docker-publish.yml`, or editing the connector registry. It lists every place the fork differs and how to resolve conflicts.
- To bring in upstream changes, follow the `sync-upstream` skill (`.claude/skills/sync-upstream/SKILL.md`).
- Run the tests with Python 3.11; see "Checks before pushing" in `FORK.md`. `tests/test_fork_invariants.py` fails when a merge removes a fork change.
- Never push to the `upstream` remote and never push all tags.
