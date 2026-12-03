"""Synchronous JSON model calls, with injectable HTTP transport for tests.

A streaming config reads server-sent events and joins them into the non-streaming response shape,
so callers never see the difference. A failed call is tried again `connection.retries` times; with `ask`,
a response the caller cannot read counts as a failure too. The last error is raised with the count noted.
"""

from collections.abc import Callable
import json
import time
from typing import TypeVar

import httpx

from backend.llm.address_guard import PublicAddressTransport, Resolver, resolve
from backend.llm.google import GoogleGenerateContent
from backend.llm.deepseek import DeepSeekChatCompletions
from backend.llm.parameters import merge_parameters
from backend.llm.recording import CallJournal
from backend.llm.sse import sse_events
from backend.schemas.models import ModelConnection, ModelResponse
from backend.schemas.presets import BuiltRequest
from backend.shared.errors import ModelCallError, ModelConfigurationError

T = TypeVar("T")
RETRY_DELAY_SECONDS = 1.0
# Statuses another try may fix; any other non-success status means the request itself is wrong.
RETRYABLE_STATUSES = {408, 429}


def _invalid_constant(value):
    raise ValueError("Response contains a non-JSON number")


def _retryable(error: Exception) -> bool:
    if isinstance(error, ModelConfigurationError):
        return False
    if isinstance(error, ModelCallError):
        if error.kind == "http":
            status = error.upstream_status or 0
            return status in RETRYABLE_STATUSES or status >= 500
        return error.kind != "response_too_large"
    return True


def _noted(error: Exception, retries: int) -> Exception:
    """The same error, its message ending with how many times the call was tried again."""
    note = f"（已重试 {retries} 次）"
    if isinstance(getattr(error, "message", None), str):
        error.message += note
    error.args = (f"{error}{note}", *error.args[1:]) if error.args else (note,)
    return error


class ModelClient:
    def __init__(self, *, transport: httpx.BaseTransport | None = None,
                 max_response_bytes: int = 8 * 1024 * 1024,
                 recording_directory=None, resolver: Resolver = resolve, also_allowed_networks=()):
        self.journal = CallJournal(recording_directory) if recording_directory else None
        self.adapters = {adapter.api_type: adapter for adapter in (GoogleGenerateContent(), DeepSeekChatCompletions())}
        self.max_response_bytes = max_response_bytes
        self.http = httpx.Client(
            transport=PublicAddressTransport(transport or httpx.HTTPTransport(), resolver, also_allowed_networks),
            follow_redirects=False, trust_env=False,
        )

    def close(self) -> None:
        self.http.close()

    def invoke(self, config: ModelConnection, request: BuiltRequest) -> ModelResponse:
        return self._retrying(config, request, lambda response: response)

    def ask(self, config: ModelConnection, request: BuiltRequest, read: Callable[[dict], T]) -> T:
        """`read` turns the response into the caller's result; an error it raises is retried like a failed call."""
        return self._retrying(config, request, lambda response: read(response.response))

    def _retrying(self, config: ModelConnection, request: BuiltRequest, read: Callable[[ModelResponse], T]) -> T:
        attempt = 0
        while True:
            try:
                return read(self._call(config, request))
            except Exception as error:
                if attempt == config.retries or not _retryable(error):
                    raise _noted(error, attempt) if attempt else error
            attempt += 1
            time.sleep(RETRY_DELAY_SECONDS)

    def _call(self, config: ModelConnection, request: BuiltRequest) -> ModelResponse:
        if config.api_type != request.api_type:
            raise ModelConfigurationError("预设目标接口与模型配置的 api_type 不一致")
        adapter = self.adapters.get(config.api_type)
        if adapter is None:
            raise ModelConfigurationError("当前不支持该 api_type")
        try:
            body = merge_parameters(config.default_parameters, request.body)
            url, headers, body = adapter.prepare(config, body)
            headers["content-type"] = "application/json"
            content = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, RecursionError) as error:
            if isinstance(error, ModelConfigurationError):
                raise
            raise ModelConfigurationError("模型请求参数必须是有效 JSON") from None
        attempt = self.journal.begin(content, api_type=config.api_type,
                                     model=body.get("model", url.rsplit("/", 1)[-1].split(":", 1)[0])) if self.journal else None
        if attempt:
            attempt.metadata["streaming"] = config.streaming
        try:
            result = self._send(url, headers, content, attempt, config.timeout_seconds,
                                adapter if config.streaming else None)
        except BaseException as error:
            if attempt:
                attempt.finish(error)
            raise
        if attempt:
            attempt.finish()
        return result

    def _send(self, url, headers, content, attempt, timeout_seconds, stream_adapter):
        timeout = httpx.Timeout(timeout_seconds, connect=10, write=30, pool=5)
        try:
            with self.http.stream("POST", url, headers=headers, content=content, timeout=timeout) as response:
                if attempt:
                    attempt.metadata["upstream_status"] = response.status_code
                    attempt.save()
                if not attempt and not 200 <= response.status_code < 300:
                    raise ModelCallError("http", "模型接口返回非成功状态", response.status_code)
                raw = bytearray()
                oversized = False
                for chunk in response.iter_bytes(chunk_size=None if attempt else 65536):
                    if attempt:
                        attempt.chunk(chunk)
                    if len(raw) + len(chunk) > self.max_response_bytes:
                        oversized = True
                        if not attempt:
                            raise ModelCallError("response_too_large", "模型响应超过长度限制")
                    if not oversized:
                        raw.extend(chunk)
                if attempt:
                    attempt.metadata["response_complete"] = True
                if not 200 <= response.status_code < 300:
                    raise ModelCallError("http", "模型接口返回非成功状态", response.status_code)
                if oversized:
                    raise ModelCallError("response_too_large", "模型响应超过长度限制")
                # A gateway may answer a streaming request with plain JSON (e.g. an error); read it as such.
                sse = stream_adapter is not None and not response.headers.get("content-type", "").startswith(
                    "application/json")
            if sse:
                return self._joined(stream_adapter, raw)
            try:
                result = json.loads(raw, parse_constant=_invalid_constant)
                if not isinstance(result, dict):
                    raise ValueError
            except (ValueError, UnicodeError, RecursionError):
                raise ModelCallError("invalid_response", "模型响应必须是有效 JSON 对象") from None
            return self._checked(result)
        except httpx.TimeoutException:
            raise ModelCallError("timeout", "模型请求超时") from None
        except httpx.HTTPError:
            raise ModelCallError("network", "模型请求连接或传输失败") from None
        except httpx.InvalidURL:
            raise ModelConfigurationError("模型请求地址不合法") from None

    @staticmethod
    def _joined(adapter, raw: bytes) -> ModelResponse:
        try:
            events = sse_events(raw)
        except (ValueError, UnicodeError, RecursionError):
            raise ModelCallError("invalid_response", "模型流式响应必须由有效 JSON 事件组成") from None
        if any("error" in event for event in events):
            raise ModelCallError("provider", "模型接口返回错误对象")
        try:
            result = adapter.join_stream(events)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise ModelCallError("invalid_response", "模型流式响应不完整或格式不正确") from None
        return ModelClient._checked(result)

    @staticmethod
    def _checked(result: dict) -> ModelResponse:
        try:
            json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
            parsed = ModelResponse(response=result)
        except (ValueError, UnicodeError, RecursionError):
            raise ModelCallError("invalid_response", "模型响应必须是有效 JSON 对象") from None
        if "error" in result:
            raise ModelCallError("provider", "模型接口返回错误对象")
        return parsed
