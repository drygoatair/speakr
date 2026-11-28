"""Contract tests for the generic OpenAI-compatible transcription connector."""

import base64
import io

import httpx
import pytest

from src.services.transcription.base import TranscriptionCapability, TranscriptionRequest
from src.services.transcription.connectors.openai_compatible import OpenAICompatibleConnector
from src.services.transcription.exceptions import (
    ConfigurationError, ProviderError, TranscriptionError,
)
from src.services.transcription.registry import ConnectorRegistry

BASE = 'https://openrouter.ai/api/v1'


def _response(status=200, payload=None, text=''):
    request = httpx.Request('POST', 'http://fake.test')
    if payload is not None:
        return httpx.Response(status, json=payload, request=request)
    return httpx.Response(status, text=text, request=request)


class FakeHttp:
    """Stands in for httpx.post / httpx.get; answers from a queue."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def _answer(self, method, url, kwargs):
        self.calls.append((method, url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def post(self, url, **kwargs):
        return self._answer('POST', url, kwargs)

    def get(self, url, **kwargs):
        return self._answer('GET', url, kwargs)


@pytest.fixture
def fake(monkeypatch):
    def install(*responses):
        http = FakeHttp(responses)
        monkeypatch.setattr(httpx, 'post', http.post)
        monkeypatch.setattr(httpx, 'get', http.get)
        return http
    return install


def _connector(**overrides):
    config = {'base_url': BASE, 'api_key': 'sk-test', 'model': 'openai/whisper-large-v3'}
    config.update(overrides)
    return OpenAICompatibleConnector(config)


def _parts(call):
    """The multipart parts of a recorded call as a list of (name, value)."""
    return [(name, value) for name, value in call[2]['files']]


def _form(call):
    """The first value of each multipart field of a recorded call."""
    out = {}
    for name, value in _parts(call):
        out.setdefault(name, value)
    return out


def _request(**overrides):
    kwargs = dict(audio_file=io.BytesIO(b'RIFFxxxx'), filename='a.wav', mime_type='audio/wav')
    kwargs.update(overrides)
    return TranscriptionRequest(**kwargs)


VERBOSE = {
    'text': 'hello world',
    'language': 'en',
    'duration': 2.0,
    'segments': [
        {'text': ' hello ', 'start': 0.0, 'end': 1.0, 'speaker': 'A'},
        {'text': 'world', 'start': 1.0, 'end': 2.0, 'speaker': 'B'},
        {'text': '  ', 'start': 2.0, 'end': 2.1},
    ],
}


# --- configuration ---------------------------------------------------------

def test_missing_base_url_raises():
    with pytest.raises(ConfigurationError):
        OpenAICompatibleConnector({'model': 'x'})


def test_unknown_request_format_raises():
    with pytest.raises(ConfigurationError):
        _connector(request_format='xml')


def test_api_key_is_optional():
    assert _connector(api_key='').api_key == ''


def test_registered_and_schema_marks_key_write_only():
    cls = ConnectorRegistry().get_connector_class('openai_compatible')
    assert cls is OpenAICompatibleConnector
    props = cls.get_config_schema()['properties']
    assert props['api_key']['writeOnly'] is True
    assert props['request_format']['enum'] == ['multipart', 'json']


def test_diarization_capability_follows_config():
    assert TranscriptionCapability.DIARIZATION not in _connector().CAPABILITIES
    assert TranscriptionCapability.DIARIZATION in _connector(diarize=True).CAPABILITIES
    # the class-level set is not mutated by an instance
    assert TranscriptionCapability.DIARIZATION not in OpenAICompatibleConnector.CAPABILITIES


def test_file_size_limit_from_config():
    assert _connector().specifications.max_file_size_bytes == 25 * 1024 * 1024
    assert _connector(max_file_size_mb=80).specifications.max_file_size_bytes == 80 * 1024 * 1024
    assert _connector(max_file_size_mb='junk').specifications.max_file_size_bytes == 25 * 1024 * 1024


def test_env_builder_defaults(monkeypatch):
    for name in ('TRANSCRIPTION_REQUEST_FORMAT', 'TRANSCRIPTION_MAX_FILE_SIZE_MB', 'ASR_DIARIZE', 'ASR_TIMEOUT'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('TRANSCRIPTION_BASE_URL', BASE + ' # comment')
    config = ConnectorRegistry()._build_config_from_env('openai_compatible')
    assert config['base_url'] == BASE
    assert config['request_format'] == 'multipart'
    assert config['max_file_size_mb'] == 25
    assert config['diarize'] is False
    assert config['hotwords_as_keyterms'] is False


# --- multipart mode --------------------------------------------------------

def test_multipart_request_and_parse(fake):
    http = fake(_response(payload=VERBOSE))
    resp = _connector().transcribe(_request(language='de', temperature=0.2))

    method, url, kwargs = http.calls[0]
    form = _form(http.calls[0])
    assert url == f'{BASE}/audio/transcriptions'
    assert kwargs['headers']['Authorization'] == 'Bearer sk-test'
    assert form['model'] == (None, 'openai/whisper-large-v3')
    assert form['response_format'] == (None, 'verbose_json')
    assert form['language'] == (None, 'de')
    assert form['temperature'] == (None, '0.2')
    assert 'diarize' not in form and 'prompt' not in form and 'keyterms[]' not in form

    assert resp.text == 'hello world'
    assert resp.language == 'en' and resp.duration == 2.0
    assert [s.text for s in resp.segments] == ['hello', 'world']  # empty segment dropped
    assert resp.speakers == ['A', 'B']
    assert resp.provider == 'openai_compatible'


def test_no_authorization_header_without_key(fake):
    http = fake(_response(payload=VERBOSE))
    _connector(api_key='').transcribe(_request())
    assert 'Authorization' not in http.calls[0][2]['headers']


def test_base_url_trailing_slash_is_trimmed(fake):
    http = fake(_response(payload=VERBOSE))
    _connector(base_url=BASE + '/').transcribe(_request())
    assert http.calls[0][1] == f'{BASE}/audio/transcriptions'


def test_prompt_and_hotwords_join_into_prompt(fake):
    http = fake(_response(payload=VERBOSE))
    _connector().transcribe(_request(prompt='A meeting.', hotwords='Speakr, WhisperX'))
    form = _form(http.calls[0])
    assert form['prompt'] == (None, 'A meeting.. Speakr, WhisperX')
    assert 'keyterms[]' not in form


def test_hotwords_as_keyterms_repeat_the_part_and_leave_the_prompt(fake):
    http = fake(_response(payload=VERBOSE))
    _connector(hotwords_as_keyterms=True).transcribe(
        _request(prompt='A meeting.', hotwords='Speakr,  WhisperX, Speakr, '))
    parts = _parts(http.calls[0])
    assert [v for n, v in parts if n == 'keyterms[]'] == [(None, 'Speakr'), (None, 'WhisperX')]
    assert dict(parts)['prompt'] == (None, 'A meeting.')


def test_keyterms_without_hotwords_or_prompt_send_neither(fake):
    http = fake(_response(payload=VERBOSE))
    _connector(hotwords_as_keyterms=True).transcribe(_request())
    names = [n for n, _ in _parts(http.calls[0])]
    assert 'keyterms[]' not in names and 'prompt' not in names


def test_model_override_wins(fake):
    http = fake(_response(payload=VERBOSE))
    resp = _connector().transcribe(_request(model='openai/whisper-1'))
    assert _form(http.calls[0])['model'] == (None, 'openai/whisper-1')
    assert resp.model == 'openai/whisper-1'


def test_missing_model_is_a_configuration_error(fake):
    fake()
    with pytest.raises(ConfigurationError):
        _connector(model='').transcribe(_request())


def test_diarize_sent_only_when_enabled_and_requested(fake):
    http = fake(_response(payload=VERBOSE), _response(payload=VERBOSE), _response(payload=VERBOSE))
    _connector(diarize=True).transcribe(_request(diarize=True))
    _connector(diarize=True).transcribe(_request(diarize=False))
    _connector(diarize=False).transcribe(_request(diarize=True))
    assert _form(http.calls[0])['diarize'] == (None, 'true')
    assert 'diarize' not in _form(http.calls[1])
    assert 'diarize' not in _form(http.calls[2])


@pytest.mark.parametrize('diarize', [False, True])
def test_every_400_is_surfaced_without_retry(fake, diarize):
    http = fake(_response(400, {'error': {'message': 'verbose_json unsupported'}}))
    with pytest.raises(ProviderError) as exc:
        _connector(diarize=diarize).transcribe(_request(diarize=diarize))
    assert len(http.calls) == 1
    assert exc.value.status_code == 400
    assert 'verbose_json unsupported' in str(exc.value)


@pytest.mark.parametrize('status', [401, 402, 429, 500])
def test_http_errors_become_provider_errors(fake, status):
    fake(_response(status, {'error': {'message': 'nope'}}))
    with pytest.raises(ProviderError) as exc:
        _connector().transcribe(_request())
    assert exc.value.status_code == status


def test_non_json_success_body_is_explained(fake):
    fake(_response(200, text='<html>docs page</html>'))
    with pytest.raises(ProviderError, match='did not return JSON'):
        _connector().transcribe(_request())


def test_timeout_becomes_transcription_error(fake):
    fake(httpx.ReadTimeout('slow'))
    with pytest.raises(TranscriptionError, match='timed out'):
        _connector(timeout=5).transcribe(_request())


# --- json mode -------------------------------------------------------------

def test_json_mode_embeds_audio_as_data_uri(fake):
    http = fake(_response(payload={'text': 'hi', 'segments': [{'text': 'hi', 'start': 0, 'end': 1, 'speaker': 'S1'}]}))
    resp = _connector(request_format='json', diarize=True, base_url='https://api.opper.ai/v3').transcribe(
        _request(language='en', prompt='ctx', hotwords='Opper', diarize=True))

    _, url, kwargs = http.calls[0]
    assert url == 'https://api.opper.ai/v3/audio/transcriptions'
    assert 'files' not in kwargs
    body = kwargs['json']
    assert body['model'] == 'openai/whisper-large-v3'
    assert body['audio'] == 'data:audio/wav;base64,' + base64.b64encode(b'RIFFxxxx').decode()
    assert body['language'] == 'en'
    assert body['prompt'] == 'ctx. Opper'
    assert body['diarize'] is True
    assert 'response_format' not in body and 'keyterms' not in body
    assert resp.speakers == ['S1']


def test_json_mode_keyterms_are_a_list_in_the_body(fake):
    http = fake(_response(payload={'text': 'hi'}))
    _connector(request_format='json', hotwords_as_keyterms=True).transcribe(
        _request(prompt='ctx', hotwords='Opper, Speakr'))
    body = http.calls[0][2]['json']
    assert body['keyterms'] == ['Opper', 'Speakr']
    assert body['prompt'] == 'ctx'


def test_json_mode_400_is_not_retried(fake):
    http = fake(_response(400, {'error': {'code': 'bad_audio', 'message': 'unsupported format'}}))
    with pytest.raises(ProviderError, match='unsupported format'):
        _connector(request_format='json').transcribe(_request())
    assert len(http.calls) == 1


# --- probe and model listing -----------------------------------------------

def test_probe_openrouter_filters_to_transcription(fake):
    http = fake(_response(payload={'data': [{'id': 'openai/whisper-1'}]}))
    result = _connector().probe()
    assert result.ok and [m['id'] for m in result.models] == ['openai/whisper-1']
    method, url, kwargs = http.calls[0]
    assert url == f'{BASE}/models'
    assert kwargs['params'] == {'output_modalities': 'transcription'}


def test_probe_other_host_lists_everything(fake):
    http = fake(_response(payload={'data': [{'id': 'whisper-large-v3'}]}))
    _connector(base_url='https://api.groq.com/openai/v1').probe()
    assert http.calls[0][2]['params'] == {}


def test_host_match_is_not_a_substring_match(fake):
    http = fake(_response(payload={'data': []}))
    _connector(base_url='https://openrouter.ai.evil.test/v1').probe()
    assert http.calls[0][2]['params'] == {}


def test_probe_reports_auth_failure(fake):
    fake(_response(401, {'error': {'message': 'Invalid key'}}))
    result = _connector().probe()
    assert not result.ok and result.status == 401 and 'Invalid key' in result.message


def test_probe_reports_unreachable(fake):
    fake(httpx.ConnectError('refused'))
    result = _connector().probe()
    assert not result.ok and 'Could not reach' in result.message


def test_list_models_follows_pagination(fake):
    http = fake(
        _response(payload={'data': [{'id': 'a'}], 'has_more': True, 'next_offset': 1}),
        _response(payload={'data': [{'id': 'b'}], 'has_more': False}),
    )
    models = _connector(base_url='https://api.opper.ai/v3').list_models()
    assert [m['id'] for m in models] == ['a', 'b']
    assert http.calls[0][2]['params'] == {'type': 'stt'}
    assert http.calls[1][2]['params'] == {'type': 'stt', 'offset': '1'}


def test_list_models_returns_empty_on_failure(fake):
    fake(_response(500, text='boom'))
    assert _connector().list_models() == []
