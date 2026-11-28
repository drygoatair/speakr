"""
Generic connector for OpenAI-compatible transcription endpoints.

Covers gateways and hosts that expose `POST {base_url}/audio/transcriptions`
without being OpenAI itself, such as OpenRouter, Groq, Together, Fireworks or
a LiteLLM proxy. The address is always the one the user configures; nothing
is assumed about the host.

Two request formats exist among such endpoints, selected by `request_format`:

- `multipart` (default): the OpenAI form upload, with `file`, `model` and the
  optional fields as form parts. Used by OpenRouter and most others.
- `json`: a JSON body with the audio embedded as a base64 data URI, for
  endpoints that take no form upload. Opper (base URL
  https://api.opper.ai/v3) is one example.

The configured model, format and options are sent as they are. What the
endpoint supports is for the user to know, so an error status, a 400 included,
is raised without a retry.

Both read the same response: `text` plus, when the endpoint returns them,
`language`, `duration` and `segments` (with a `speaker` on each when the model
diarizes).
"""

import base64
import logging
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

import httpx

from ..base import (
    BaseTranscriptionConnector,
    TranscriptionCapability,
    TranscriptionRequest,
    TranscriptionResponse,
    TranscriptionSegment,
    ConnectorSpecifications,
    PROBE_TIMEOUT_SECONDS,
    ProbeResult,
    probe_failure,
    probe_result_from_response,
)
from ..exceptions import TranscriptionError, ConfigurationError, ProviderError
from src.utils.error_body import summarize_error_body
from src.utils.error_text import log_failure

logger = logging.getLogger(__name__)

REQUEST_FORMATS = ('multipart', 'json')
DEFAULT_MAX_FILE_SIZE_MB = 25
DEFAULT_TIMEOUT_SECONDS = 1800

# Hosts that can list only their transcription models, by query parameter on
# the models listing. Any other host gets the full listing.
_MODEL_LIST_QUERIES = (
    ('openrouter.ai', {'output_modalities': 'transcription'}),
    ('opper.ai', {'type': 'stt'}),
)
_MAX_MODEL_PAGES = 10


def _host_matches(base_url: str, domain: str) -> bool:
    host = (urlparse(base_url).hostname or '').lower()
    return host == domain or host.endswith('.' + domain)


def _error_detail(response: httpx.Response) -> str:
    """The message of an error response, summarised for the log and the UI."""
    detail = ''
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get('error')
            if isinstance(error, dict):
                detail = error.get('message') or ''
            elif isinstance(error, str):
                detail = error
            detail = detail or payload.get('message') or payload.get('detail') or ''
    except ValueError:
        pass
    return summarize_error_body(str(detail or response.text or ''), 500)


class OpenAICompatibleConnector(BaseTranscriptionConnector):
    """Connector for transcription endpoints that follow the OpenAI audio API."""

    CAPABILITIES: Set[TranscriptionCapability] = {
        TranscriptionCapability.TIMESTAMPS,
        TranscriptionCapability.LANGUAGE_DETECTION,
        TranscriptionCapability.LANGUAGE_SELECTION,
        # Hotwords go into the free-text `prompt` with the initial prompt, or
        # as a `keyterms` list when `hotwords_as_keyterms` is on.
        TranscriptionCapability.HOTWORDS,
        TranscriptionCapability.INITIAL_PROMPT,
        # DIARIZATION is added per instance when `diarize` is on.
    }
    PROVIDER_NAME = "openai_compatible"
    DISPLAY_NAME = "OpenAI-compatible endpoint"
    DESCRIPTION = ("Any endpoint with an OpenAI-style audio transcription API, such as "
                   "OpenRouter, Groq or a LiteLLM proxy, with a form or JSON request format.")
    # Hosts mix chat and audio models in one listing, and no id pattern is
    # reliable across them, so every listed model is offered.
    MODEL_FILTERS = ()

    # Replaced per instance in __init__ from max_file_size_mb.
    SPECIFICATIONS = ConnectorSpecifications(
        max_file_size_bytes=DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024,
        handles_chunking_internally=False,
        recommended_chunk_seconds=600,
    )

    def __init__(self, config: Dict[str, Any]):
        self.base_url = (config.get('base_url') or '').strip().rstrip('/')
        self.api_key = config.get('api_key') or ''
        self.model = (config.get('model') or '').strip()
        self.request_format = (config.get('request_format') or 'multipart').strip().lower()
        self.diarize = bool(config.get('diarize', False))
        self.hotwords_as_keyterms = bool(config.get('hotwords_as_keyterms', False))
        self._timeout = _positive_int(config.get('timeout'), DEFAULT_TIMEOUT_SECONDS)
        max_mb = _positive_int(config.get('max_file_size_mb'), DEFAULT_MAX_FILE_SIZE_MB)

        super().__init__(config)

        self.SPECIFICATIONS = ConnectorSpecifications(
            max_file_size_bytes=max_mb * 1024 * 1024,
            handles_chunking_internally=False,
            recommended_chunk_seconds=600,
        )
        if self.diarize:
            self.CAPABILITIES = self.CAPABILITIES | {TranscriptionCapability.DIARIZATION}

    def _validate_config(self) -> None:
        if not self.config.get('base_url'):
            raise ConfigurationError(
                "base_url is required for the OpenAI-compatible connector "
                "(e.g. https://openrouter.ai/api/v1). Set TRANSCRIPTION_BASE_URL."
            )
        if self.request_format not in REQUEST_FORMATS:
            raise ConfigurationError(
                f"Unknown request_format {self.request_format!r}. Valid values: {list(REQUEST_FORMATS)}"
            )

    # ------------------------------------------------------------------ HTTP

    def _headers(self) -> Dict[str, str]:
        headers = {
            "HTTP-Referer": "https://github.com/murtaza-nasir/speakr",
            "X-Title": "Speakr - AI Audio Transcription",
            "User-Agent": "Speakr/1.0 (https://github.com/murtaza-nasir/speakr)",
        }
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'
        return headers

    def _post(self, request: TranscriptionRequest, model: str, diarize: bool) -> httpx.Response:
        """Send one transcription request in the configured format."""
        hotwords = [w.strip() for w in (request.hotwords or '').split(',') if w.strip()]
        hotwords = list(dict.fromkeys(hotwords))
        keyterms: List[str] = []
        prompt_parts = [request.prompt] if request.prompt else []
        if self.hotwords_as_keyterms:
            keyterms = hotwords
        elif hotwords:
            prompt_parts.append(', '.join(hotwords))
        prompt = '. '.join(prompt_parts) if prompt_parts else None
        url = f'{self.base_url}/audio/transcriptions'
        timeout = httpx.Timeout(None, connect=30.0, read=float(self._timeout), write=float(self._timeout))

        request.audio_file.seek(0)
        if self.request_format == 'json':
            mime = request.mime_type or 'application/octet-stream'
            encoded = base64.b64encode(request.audio_file.read()).decode('ascii')
            body: Dict[str, Any] = {'model': model, 'audio': f'data:{mime};base64,{encoded}'}
            if request.language:
                body['language'] = request.language
            if prompt:
                body['prompt'] = prompt
            if keyterms:
                body['keyterms'] = keyterms
            if diarize:
                body['diarize'] = True
            if request.temperature is not None:
                body['temperature'] = request.temperature
            return httpx.post(url, json=body, headers=self._headers(), timeout=timeout)

        # A list of parts, not a dict: `keyterms[]` repeats once per term.
        parts: List[Any] = [
            ('file', (request.filename or 'audio.wav', request.audio_file,
                      request.mime_type or 'application/octet-stream')),
            ('model', (None, model)),
            ('response_format', (None, 'verbose_json')),
        ]
        if request.language:
            parts.append(('language', (None, request.language)))
        if prompt:
            parts.append(('prompt', (None, prompt)))
        for term in keyterms:
            parts.append(('keyterms[]', (None, term)))
        if diarize:
            parts.append(('diarize', (None, 'true')))
        if request.temperature is not None:
            parts.append(('temperature', (None, str(request.temperature))))
        return httpx.post(url, files=parts, headers=self._headers(), timeout=timeout)

    # ------------------------------------------------------------ transcribe

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResponse:
        try:
            model = self._effective_model(request)
            if not model:
                raise ConfigurationError(
                    "No model is set. Set TRANSCRIPTION_MODEL or choose a model for this endpoint."
                )
            diarize = bool(self.diarize and request.diarize)

            logger.info(f"OpenAI-compatible transcription: format={self.request_format}, "
                        f"model={model}, diarize={diarize}")
            # Every error status, a 400 included, is raised as it is: what the
            # endpoint supports is for the user who configured it to know.
            response = self._post(request, model, diarize)

            if response.status_code >= 400:
                detail = _error_detail(response)
                logger.error(f"OpenAI-compatible request failed: HTTP {response.status_code}")
                raise ProviderError(
                    f"Transcription request failed (status {response.status_code}): {detail}",
                    provider=self.PROVIDER_NAME,
                    status_code=response.status_code,
                )

            try:
                data = response.json()
            except ValueError as e:
                raise ProviderError(
                    "The endpoint did not return JSON. Check that the base URL ends where "
                    "'/audio/transcriptions' begins (e.g. https://openrouter.ai/api/v1).",
                    provider=self.PROVIDER_NAME,
                    status_code=response.status_code,
                ) from e
            if not isinstance(data, dict):
                raise ProviderError("The endpoint returned an unexpected response.",
                                    provider=self.PROVIDER_NAME, status_code=response.status_code)
            return self._parse_response(data, model)

        except (ProviderError, ConfigurationError):
            raise
        except httpx.TimeoutException as e:
            logger.error(f"OpenAI-compatible request timed out after {self._timeout}s")
            raise TranscriptionError(
                f"Transcription request timed out after {self._timeout}s") from e
        except Exception as e:
            log_failure(logger, logging.ERROR, "OpenAI-compatible transcription failed", e)
            raise TranscriptionError(f"Transcription failed: {e}") from e

    def _parse_response(self, data: Dict[str, Any], model: str) -> TranscriptionResponse:
        segments: List[TranscriptionSegment] = []
        for seg in data.get('segments') or []:
            if not isinstance(seg, dict):
                continue
            text = (seg.get('text') or '').strip()
            if not text:
                continue
            speaker = seg.get('speaker')
            segments.append(TranscriptionSegment(
                text=text,
                speaker=str(speaker) if speaker not in (None, '') else None,
                start_time=seg.get('start'),
                end_time=seg.get('end'),
                confidence=seg.get('confidence'),
            ))

        # Distinct speakers in order of first appearance.
        speakers = list(dict.fromkeys(s.speaker for s in segments if s.speaker))
        duration = data.get('duration')

        return TranscriptionResponse(
            text=data.get('text') or '',
            segments=segments or None,
            language=data.get('language'),
            duration=float(duration) if isinstance(duration, (int, float)) else None,
            speakers=speakers or None,
            provider=self.PROVIDER_NAME,
            model=model,
            raw_response=data,
        )

    # ------------------------------------------------- model discovery, probe

    def _models_params(self) -> Dict[str, str]:
        for domain, params in _MODEL_LIST_QUERIES:
            if _host_matches(self.base_url, domain):
                return dict(params)
        return {}

    def probe(self) -> ProbeResult:
        try:
            response = httpx.get(
                f'{self.base_url}/models',
                params=self._models_params(),
                headers=self._headers(),
                timeout=PROBE_TIMEOUT_SECONDS,
            )
        except httpx.HTTPError as error:
            return probe_failure(error)
        return probe_result_from_response(response)

    def list_models(self) -> List[Dict[str, Any]]:
        """Models of the endpoint's listing, following pagination where it has any."""
        models: List[Dict[str, Any]] = []
        params = self._models_params()
        try:
            for _ in range(_MAX_MODEL_PAGES):
                response = httpx.get(f'{self.base_url}/models', params=params,
                                     headers=self._headers(), timeout=PROBE_TIMEOUT_SECONDS)
                result = probe_result_from_response(response)
                if not result.ok:
                    break
                models.extend(result.models)
                try:
                    payload = response.json()
                except ValueError:
                    break
                next_offset = payload.get('next_offset') if isinstance(payload, dict) else None
                if not (isinstance(payload, dict) and payload.get('has_more') and next_offset is not None):
                    break
                params = {**params, 'offset': str(next_offset)}
        except httpx.HTTPError as e:
            logger.warning(f"openai_compatible /models listing failed: {e}")
        return models

    def health_check(self) -> bool:
        return bool(self.config.get('base_url'))

    @classmethod
    def get_config_schema(cls) -> Dict[str, Any]:
        return {
            "type": "object",
            "required": ["base_url", "model"],
            "properties": {
                "base_url": {
                    "type": "string",
                    "examples": ["https://openrouter.ai/api/v1", "https://api.groq.com/openai/v1",
                                 "https://api.opper.ai/v3"],
                    "description": "Address up to, not including, /audio/transcriptions",
                },
                "api_key": {
                    "type": "string",
                    "writeOnly": True,
                    "default": "",
                    "description": "API key (optional for endpoints without authentication)",
                },
                "model": {
                    "type": "string",
                    "examples": ["openai/whisper-large-v3", "openai/whisper-1"],
                    "description": "Model id as the endpoint names it",
                },
                "request_format": {
                    "type": "string",
                    "enum": list(REQUEST_FORMATS),
                    "default": "multipart",
                    "description": ("multipart is the OpenAI form upload. json is a JSON body with the "
                                    "audio inline, for endpoints without form uploads (e.g. Opper)."),
                },
                "hotwords_as_keyterms": {
                    "type": "boolean",
                    "default": False,
                    "description": ("Send hotwords as a keyterms list. When off, they are added to the "
                                    "prompt. Turn on only when the endpoint accepts keyterms."),
                },
                "diarize": {
                    "type": "boolean",
                    "default": False,
                    "description": ("Turn on when the model can label speakers. The endpoint rejects "
                                    "the request when the model cannot."),
                },
                "timeout": {
                    "type": "integer",
                    "default": DEFAULT_TIMEOUT_SECONDS,
                    "description": "Request timeout in seconds",
                },
                "max_file_size_mb": {
                    "type": "integer",
                    "default": DEFAULT_MAX_FILE_SIZE_MB,
                    "description": "Largest audio file per request in MB; larger recordings are split",
                },
            },
        }


def _positive_int(value: Any, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default
