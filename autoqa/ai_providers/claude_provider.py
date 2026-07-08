"""
Claude (Anthropic) API 프로바이더

설치: pip install anthropic
환경변수: ANTHROPIC_API_KEY (또는 생성자에 직접 api_key 전달)
"""

from __future__ import annotations

from autoqa.ai_providers.base_provider import BaseLLMProvider


class ClaudeAIClient(BaseLLMProvider):
    """Anthropic Claude API를 사용하는 AIClient 구현체"""

    # 주의: Claude API는 GPT/Gemini와 달리 "최신 모델을 자동으로 가리키는 별칭"을
    # 제공하지 않는다. claude-sonnet-4-6 같은 dateless ID는 별칭이 아니라 고정된
    # 모델 스냅샷 그 자체이며, Anthropic이 모델을 업데이트하면 새 ID로 출시된다
    # (예: claude-sonnet-4-6 -> claude-sonnet-4-7). 따라서 이 기본값은 시간이
    # 지나면 구식이 될 수 있으니, 새 모델이 나오면 이 값을 직접 갱신하거나
    # config.yaml의 model 필드에 원하는 버전을 명시해야 한다.
    DEFAULT_MODEL = "claude-sonnet-4-6"

    def __init__(self, api_key: str | None = None, model: str | None = None, max_tokens: int = 8192, reference_content: str = "", form_content: str = "") -> None:
        super().__init__(model=model or self.DEFAULT_MODEL, max_tokens=max_tokens, reference_content=reference_content, form_content=form_content)
        try:
            import anthropic
        except ImportError as exc:
            raise ImportError(
                "anthropic 패키지가 필요합니다. 'pip install anthropic'으로 설치하세요."
            ) from exc

        # api_key=None이면 anthropic 라이브러리가 자동으로 ANTHROPIC_API_KEY 환경변수를 사용한다.
        self._client = anthropic.AsyncAnthropic(api_key=api_key)

    async def _complete(self, system: str, user_prompt: str) -> str:
        response = await self._client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": user_prompt}],
        )
        # Claude 응답은 content 블록 리스트로 온다. text 블록만 모아 합친다.
        return "".join(block.text for block in response.content if block.type == "text")
