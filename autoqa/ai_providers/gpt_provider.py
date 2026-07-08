"""
GPT (OpenAI) API 프로바이더

설치: pip install openai
환경변수: OPENAI_API_KEY (또는 생성자에 직접 api_key 전달)
"""

from __future__ import annotations

import asyncio

from autoqa.ai_providers.base_provider import BaseLLMProvider
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)

# Rate limit 재시도 설정
_MAX_RETRIES = 5
_RETRY_BASE_DELAY = 2.0  # 초 (지수 백오프 기준)


class GPTAIClient(BaseLLMProvider):
    """OpenAI GPT API를 사용하는 AIClient 구현체"""

    # gpt-4o: JSON 출력이 안정적이고 system 역할을 완전 지원하는 범용 모델.
    # chat-latest / o-series 모델은 system 역할 미지원 및 content=None 반환 문제가 있어 제외.
    DEFAULT_MODEL = "gpt-4o"

    def __init__(self, api_key: str | None = None, model: str | None = None, max_tokens: int = 8192, reference_content: str = "", form_content: str = "") -> None:
        super().__init__(model=model or self.DEFAULT_MODEL, max_tokens=max_tokens, reference_content=reference_content, form_content=form_content)
        try:
            import openai
            self._openai = openai
        except ImportError as exc:
            raise ImportError(
                "openai 패키지가 필요합니다. 'pip install openai'으로 설치하세요."
            ) from exc

        self._client = openai.AsyncOpenAI(api_key=api_key)

    async def _call_with_retry(self, **kwargs) -> object:
        """Rate limit(429) 발생 시 지수 백오프로 최대 _MAX_RETRIES회 재시도한다.
        insufficient_quota(크레딧 소진)는 재시도 없이 즉시 중단한다.
        """
        for attempt in range(_MAX_RETRIES):
            try:
                return await self._client.chat.completions.create(**kwargs)
            except self._openai.RateLimitError as exc:
                err_str = str(exc)
                if "insufficient_quota" in err_str:
                    logger.error(
                        "[OpenAI 크레딧 소진] API 사용 한도 초과 — "
                        "platform.openai.com/account/billing 에서 크레딧을 충전하거나 "
                        "config.yaml의 provider를 'claude'로 변경하세요."
                    )
                    raise
                if attempt == _MAX_RETRIES - 1:
                    raise
                delay = _RETRY_BASE_DELAY * (2 ** attempt)
                logger.warning(
                    "[Rate Limit] 429 응답 — %d초 후 재시도 (%d/%d): %s",
                    delay, attempt + 1, _MAX_RETRIES, exc,
                )
                await asyncio.sleep(delay)
        raise RuntimeError("재시도 초과")  # unreachable

    async def _complete(self, system: str, user_prompt: str) -> str:
        response = await self._call_with_retry(
            model=self.model,
            max_completion_tokens=self.max_tokens,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_prompt},
            ],
        )
        return self._extract_content(response)

    async def _complete_json(self, system: str, user_prompt: str) -> str:
        """JSON 응답이 보장되어야 하는 호출에 사용. response_format=json_object로 잘린 JSON 방지."""
        response = await self._call_with_retry(
            model=self.model,
            max_completion_tokens=self.max_tokens,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_prompt},
            ],
        )
        return self._extract_content(response)

    def _extract_content(self, response) -> str:
        choice = response.choices[0]
        content = choice.message.content

        if not content:
            logger.error(
                "GPT 응답 content가 비어 있습니다. finish_reason=%s, model=%s",
                choice.finish_reason, response.model,
            )
            raw = getattr(choice.message, "reasoning_content", None)
            if raw:
                logger.warning("reasoning_content 폴백 사용")
                return raw
            return ""

        return content
