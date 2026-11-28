"""Guards for what this fork changes on top of upstream (see FORK.md).

An upstream merge that silently reverts one of these changes fails here.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / '.github' / 'workflows' / 'docker-publish.yml'
# The fork's own image; `whisperx-asr-service` is a different, upstream image.
UPSTREAM_IMAGE = re.compile(r'(?<![/.\w-])learnedmachine/speakr(?![\w-])')


def _text(path):
    return Path(path).read_text(encoding='utf-8')


def test_publish_workflow_targets_ghcr():
    text = _text(WORKFLOW)
    assert re.search(r'^\s*REGISTRY:\s*ghcr\.io\s*$', text, re.M)
    assert re.search(r'^\s*IMAGE_NAME:\s*drygoatair/speakr\s*$', text, re.M)
    assert 'secrets.GITHUB_TOKEN' in text
    assert 'github.actor' in text


def test_publish_workflow_has_no_docker_hub_leftovers():
    text = _text(WORKFLOW)
    assert 'DOCKERHUB' not in text
    assert 'docker.io' not in text
    assert UPSTREAM_IMAGE.search(text) is None


def test_both_build_jobs_may_push_packages():
    text = _text(WORKFLOW)
    assert text.count('packages: write') >= 2


def _published_files():
    for pattern in ('config/*.yml', 'docs/**/*.md', 'docs/*.md', 'README.md', 'mkdocs.yml'):
        yield from ROOT.glob(pattern)


def test_no_file_points_users_at_the_upstream_image():
    offenders = [str(p.relative_to(ROOT)) for p in _published_files()
                 if UPSTREAM_IMAGE.search(_text(p))]
    assert offenders == []


def test_compose_example_uses_the_fork_image():
    assert re.search(r'image:\s*ghcr\.io/drygoatair/speakr:', _text(ROOT / 'config' / 'docker-compose.example.yml'))


def test_version_is_an_upstream_version_with_an_optional_fork_number():
    version = _text(ROOT / 'VERSION').strip()
    assert re.fullmatch(r'v\d+\.\d+\.\d+(\.\d+)?', version), version


def test_openai_compatible_connector_is_wired_in_everywhere():
    from src.services.asr_config import ENV_CONNECTOR_NAMES
    from src.services.transcription.connectors import OpenAICompatibleConnector
    from src.services.transcription.registry import ConnectorRegistry

    assert ConnectorRegistry().get_connector_class('openai_compatible') is OpenAICompatibleConnector
    assert ENV_CONNECTOR_NAMES['openai_compatible'] == 'openai-compatible'
    assert 'openai_compatible: ' in _text(ROOT / 'static/js/modules/admin/asr-models.js')
    config = ConnectorRegistry()._build_config_from_env('openai_compatible')
    assert {'base_url', 'request_format', 'hotwords_as_keyterms'} <= set(config)


@pytest.mark.parametrize('locale', sorted((ROOT / 'static' / 'locales').glob('*.json')))
def test_locales_label_the_connector_fields(locale):
    text = _text(locale)
    for key in ('request_format', 'hotwords_as_keyterms', 'max_file_size_mb'):
        assert f'"{key}"' in text, f'{locale.name} lacks a label for {key}'
