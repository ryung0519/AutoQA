"""
Gemini (Google) API 프로바이더

설치: pip install google-genai
환경변수: GEMINI_API_KEY (또는 생성자에 직접 api_key 전달)
"""

from __future__ import annotations

from autoqa.ai_providers.base_provider import BaseLLMProvider


class GeminiAIClient(BaseLLMProvider):
    """Google Gemini API를 사용하는 AIClient 구현체"""

    # "gemini-flash-latest"는 Google이 제공하는 자동 갱신 별칭으로, 해당 모델
    # variation의 최신 릴리스(현재 Gemini 3.5 Flash)로 2주 사전 공지 후 자동 교체된다.
    # 운영 환경에서 결과의 일관성이 중요하다면 특정 버전 문자열(예: "gemini-3.5-flash")로
    # 고정하는 것을 권장한다.
    DEFAULT_MODEL = "gemini-flash-latest"

    def __init__(self, api_key: str | None = None, model: str | None = None, max_tokens: int = 2000) -> None:
        super().__init__(model=model or self.DEFAULT_MODEL, max_tokens=max_tokens)
        try:
            from google import genai
        except ImportError as exc:
            raise ImportError(
                "google-genai 패키지가 필요합니다. 'pip install google-genai'으로 설치하세요."
            ) from exc

        # api_key=None이면 genai 라이브러리가 자동으로 GEMINI_API_KEY 환경변수를 사용한다.
        self._client = genai.Client(api_key=api_key)

    async def _complete(self, system: str, user_prompt: str) -> str:
        # google-genai SDK는 동기 client.models.generate_content를 제공한다.
        # 비동기 인터페이스 통일을 위해 client.aio.models를 사용한다.
        response = await self._client.aio.models.generate_content(
            model=self.model,
            contents=user_prompt,
            config={
                "system_instruction": system,
                "max_output_tokens": self.max_tokens,
            },
        )
        return response.text or ""
