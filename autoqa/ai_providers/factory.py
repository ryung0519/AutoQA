"""
AI 프로바이더 팩토리

"어떤 AI를 쓸지"를 코드 곳곳에 흩어놓지 않고 이 파일 한 곳에서만 결정하게 한다.
오케스트레이터/main.py는 이 create_ai_client()만 호출하면 되고,
Mock인지 Claude인지 GPT인지 Gemini인지는 환경변수 또는 인자로만 결정된다.

사용법:
    # 1) 환경변수로 선택 (.env 또는 export AUTOQA_AI_PROVIDER=claude)
    client = create_ai_client()

    # 2) 코드에서 직접 지정
    client = create_ai_client(provider="gpt", api_key="sk-...", model="gpt-4o")

    # 3) 키 없이 mock으로 구조만 검증
    client = create_ai_client(provider="mock")
"""

from __future__ import annotations

import os

from autoqa.utils.ai_client import AIClient, MockAIClient

# 프로바이더 이름 -> 구현체를 만드는 lazy import 함수.
# 여기서 바로 import하지 않는 이유: anthropic/openai/google-genai 패키지가 설치되지 않은
# 환경에서도 mock만 쓰고 싶을 때 ImportError 없이 동작해야 하기 때문이다.


def _build_claude(api_key: str | None, model: str | None, reference_content: str = "", form_content: str = "") -> AIClient:
    from autoqa.ai_providers.claude_provider import ClaudeAIClient

    return ClaudeAIClient(api_key=api_key, model=model, reference_content=reference_content, form_content=form_content)


def _build_gpt(api_key: str | None, model: str | None, reference_content: str = "", form_content: str = "") -> AIClient:
    from autoqa.ai_providers.gpt_provider import GPTAIClient

    return GPTAIClient(api_key=api_key, model=model, reference_content=reference_content, form_content=form_content)


def _build_gemini(api_key: str | None, model: str | None, reference_content: str = "", form_content: str = "") -> AIClient:
    from autoqa.ai_providers.gemini_provider import GeminiAIClient

    return GeminiAIClient(api_key=api_key, model=model, reference_content=reference_content, form_content=form_content)


def _build_mock(api_key: str | None, model: str | None, reference_content: str = "", form_content: str = "") -> AIClient:
    return MockAIClient()


# 프로바이더 이름 -> (빌더 함수, 기본 API 키 환경변수명)
PROVIDER_REGISTRY: dict[str, tuple] = {
    "claude": (_build_claude, "ANTHROPIC_API_KEY"),
    "gpt": (_build_gpt, "OPENAI_API_KEY"),
    "openai": (_build_gpt, "OPENAI_API_KEY"),
    "gemini": (_build_gemini, "GEMINI_API_KEY"),
    "mock": (_build_mock, None),
}


class UnknownProviderError(Exception):
    pass


def create_ai_client(
    provider: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    reference_content: str = "",
    form_content: str = "",
) -> AIClient:
    """
    설정에 따라 AIClient 구현체를 생성한다.

    provider: "claude" | "gpt" | "openai" | "gemini" | "mock"
              None이면 환경변수 AUTOQA_AI_PROVIDER를 보고, 그것도 없으면 "mock"으로 fallback한다.
    api_key:  None이면 각 프로바이더의 기본 환경변수(ANTHROPIC_API_KEY 등)를 사용한다.
    model:    None이면 각 프로바이더의 기본 모델을 사용한다.
    """
    provider = (provider or os.environ.get("AUTOQA_AI_PROVIDER") or "mock").lower()

    if provider not in PROVIDER_REGISTRY:
        valid = ", ".join(PROVIDER_REGISTRY.keys())
        raise UnknownProviderError(f"알 수 없는 provider '{provider}'. 사용 가능: {valid}")

    builder, default_key_env = PROVIDER_REGISTRY[provider]
    resolved_key = api_key or (os.environ.get(default_key_env) if default_key_env else None)
    return builder(resolved_key, model, reference_content, form_content)
