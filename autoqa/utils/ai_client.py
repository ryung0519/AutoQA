"""
AI 판단 클라이언트 인터페이스

기획서에서 "AI가 사이트를 탐색", "AI가 비동작 맥락을 서술형으로 기록" 등
실제 LLM 추론이 필요한 모든 지점을 이 인터페이스 하나로 모은다.

이 파일은 인터페이스(AIClient)와 Mock 구현체(MockAIClient)만 담는다.
실제 프로바이더 구현체(Claude/GPT/Gemini)는 autoqa/ai_providers/ 패키지에
별도 파일로 두고, autoqa/ai_providers/factory.py에서 설정값에 따라
원하는 구현체를 선택해 만들어 쓴다.

오케스트레이터/모듈 코드는 이 AIClient 인터페이스만 보고 동작하므로,
어떤 프로바이더를 선택하든 나머지 코드는 한 줄도 건드릴 필요가 없다.

교체 예시:
    client: AIClient = MockAIClient()                    # 키 없이 구조 검증
    client: AIClient = ClaudeAIClient(api_key="sk-ant-")  # 실제 Claude API
    client: AIClient = GPTAIClient(api_key="sk-...")      # 실제 OpenAI API
    client: AIClient = GeminiAIClient(api_key="...")      # 실제 Gemini API
"""

from __future__ import annotations

import random
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from autoqa.core.models import (
    ActionPlan,
    ActionStep,
    ActionType,
    ExecutionJudgement,
    FeatureCategoryLevel,
    FeatureNode,
    PageElement,
    TestCase,
    TestResultStatus,
)
from autoqa.fixtures.scenario_fixtures import get_default_fixture, get_fixture


@dataclass
class SiteExplorationResult:
    """1단계: AI가 사이트를 탐색하고 돌려주는 1차 기능 리스트 초안"""
    nodes: list[FeatureNode]


@dataclass
class TCGenerationResult:
    """2단계: AI가 생성한 TC 묶음 (정상 + 네거티브 케이스 포함)"""
    test_cases: list[TestCase]


@dataclass
class FailureAnalysis:
    """4단계: F(Fail) 판정 시 AI가 작성하는 상세 비동작 맥락"""
    detail_summary: str


@dataclass
class DiscoveredFeaturesResult:
    """TC 실행 후 페이지 상태 변화에서 새로 발견된 기능 목록"""
    new_features: list[FeatureNode]


@dataclass
class AdditionalTCResult:
    """TC 실행 결과를 보고 AI가 추가로 필요하다고 판단한 TC 목록"""
    additional_tcs: list[TestCase]


@dataclass
class PageSnapshot:
    """
    1단계 탐색 / 3단계 실행 시 AI에게 넘기는 '현재 페이지 상태'의 표준 표현.
    실제 프로바이더 구현체는 이 스냅샷을 프롬프트에 그대로 넣어 판단을 요청한다.
    """
    url: str
    title: str = ""
    visible_text: str = ""           # 페이지의 보이는 텍스트 (너무 길면 잘라서 사용)
    elements: list[PageElement] = field(default_factory=list)
    links: list[str] = field(default_factory=list)  # 같은 사이트 내부로 보이는 링크 후보


class AIClient(ABC):
    """AI 판단이 필요한 모든 지점의 공통 인터페이스"""

    # ── 1단계: 메뉴 트리 탐색 ───────────────────────────────────────
    @abstractmethod
    async def classify_site_structure(
        self, target_url: str, page_snapshots: list[PageSnapshot]
    ) -> SiteExplorationResult:
        """
        1단계: 크롤러가 수집한 여러 페이지의 스냅샷(PageSnapshot)을 받아
        대/중/소분류 기능 리스트로 분류한다.
        실제 페이지 방문/링크 수집은 TreeExplorer(크롤러)가 담당하고,
        AI는 "수집된 결과를 어떻게 분류할지"만 판단한다 (역할 분리).
        """
        raise NotImplementedError

    # ── 2단계: TC 생성 ──────────────────────────────────────────────
    @abstractmethod
    async def generate_test_cases(
        self, feature: FeatureNode, has_login: bool, has_input_field: bool, has_file_upload: bool
    ) -> TCGenerationResult:
        """2단계: 단일 기능에 대해 100% 조건 커버리지 TC + 필요시 네거티브 TC를 생성한다"""
        raise NotImplementedError

    # ── 3단계: 실제 클릭/실행 ───────────────────────────────────────
    @abstractmethod
    async def plan_actions(self, tc: TestCase, snapshot: PageSnapshot, failure_context: str = "") -> ActionPlan:
        """
        3단계: TC 시나리오/입력값과 현재 페이지의 요소 목록(snapshot)을 보고
        "어떤 요소를 어떻게 조작해야 하는지"를 ActionPlan으로 돌려준다.
        failure_context: 이전 시도 실패 정보 — reflection loop 재시도 시 전달.
        매칭에 확신이 없으면 ActionPlan.is_confident=False를 반환해야 하며,
        이 경우 실행기는 클릭을 시도하지 않고 BLOCKED 처리한다.
        """
        raise NotImplementedError

    @abstractmethod
    async def judge_execution_result(
        self, tc: TestCase, before: PageSnapshot, after: PageSnapshot
    ) -> ExecutionJudgement:
        """3단계: 액션 실행 전/후 페이지 스냅샷을 비교해 PASS/FAIL을 판정한다"""
        raise NotImplementedError

    @abstractmethod
    async def judge_popup_action(self, popup_text: str) -> str | None:
        """3단계: 팝업에서 닫기에 해당하는 상용 구문을 찾아 반환한다 (없으면 None)"""
        raise NotImplementedError

    # ── 3단계 확장: TC 실행 후 추가 TC 자동 제안 ───────────────────────
    @abstractmethod
    async def suggest_additional_tcs(
        self,
        tc: TestCase,
        failure_observation: str,
        snapshot: "PageSnapshot",
    ) -> AdditionalTCResult:
        """
        TC FAIL 직후, AI가 이 실패를 더 깊이 파악하기 위해 추가 TC가 필요한지 판단한다.
        필요 없으면 additional_tcs=[]를 반환한다. 최대 2개로 제한한다.
        """
        raise NotImplementedError

    # ── 3단계 확장: TC 실행 후 신규 기능 동적 발견 ─────────────────────
    @abstractmethod
    async def discover_new_features(
        self,
        existing_feature_names: list[str],
        snapshot: "PageSnapshot",
        trigger_feature_name: str,
    ) -> DiscoveredFeaturesResult:
        """
        TC 실행(PASS) 직후 페이지 스냅샷을 보고, 기존 기능 리스트에 없는
        신규 테스트 대상 기능이 생겼는지 탐지한다.
        예: '게시글 작성' TC 실행 후 목록에 수정/삭제 버튼이 새로 나타난 경우.
        새 기능이 없으면 new_features=[]를 반환한다.
        """
        raise NotImplementedError

    # ── 4단계: 결과 리포팅 ──────────────────────────────────────────
    @abstractmethod
    async def analyze_failure(
        self, scenario: str, expected_output: str, actual_observation: str
    ) -> FailureAnalysis:
        """4단계: Fail 케이스에 대한 구체적 비동작/동작 맥락 서술을 생성한다"""
        raise NotImplementedError


class MockAIClient(AIClient):
    """
    실제 LLM 호출 없이 동작을 흉내내는 mock 구현체.
    API 키 없이 오케스트레이터/워크플로우 골격을 검증하기 위한 용도이며,
    추후 ClaudeAIClient 등으로 그대로 교체 가능하다.
    """

    STANDARD_CLOSE_PHRASES = ["X", "닫기", "Close", "취소"]

    async def classify_site_structure(
        self, target_url: str, page_snapshots: list[PageSnapshot]
    ) -> SiteExplorationResult:
        # mock에서는 크롤링 결과를 무시하고 데모용 3단 트리 구조를 고정 생성한다.
        major = FeatureNode(
            name="회원관리", level=FeatureCategoryLevel.MAJOR, url=target_url,
            description="사용자 계정 생성, 로그인, 프로필 관리 등 회원 관련 전반을 담당하는 영역",
        )
        middle_login = FeatureNode(
            name="로그인", level=FeatureCategoryLevel.MIDDLE, parent_id=major.id,
            url=f"{target_url}/login",
            description="아이디/비밀번호를 이용해 서비스에 접근하는 인증 기능",
        )
        minor_login = FeatureNode(
            name="아이디/비밀번호 로그인",
            level=FeatureCategoryLevel.MINOR,
            parent_id=middle_login.id,
            url=f"{target_url}/login",
            description="등록된 아이디와 비밀번호를 입력해 로그인하는 기본 인증 방식",
        )
        middle_login.children.append(minor_login)
        major.children.append(middle_login)

        middle_upload = FeatureNode(
            name="프로필 관리", level=FeatureCategoryLevel.MIDDLE, parent_id=major.id,
            url=f"{target_url}/profile",
            description="사용자 개인 정보 및 프로필 이미지를 조회·수정하는 기능",
        )
        minor_upload = FeatureNode(
            name="프로필 이미지 업로드",
            level=FeatureCategoryLevel.MINOR,
            parent_id=middle_upload.id,
            url=f"{target_url}/profile",
            description="사용자가 자신의 프로필 사진을 업로드하거나 변경하는 기능",
        )
        middle_upload.children.append(minor_upload)
        major.children.append(middle_upload)

        return SiteExplorationResult(nodes=[major])

    async def generate_test_cases(
        self, feature: FeatureNode, has_login: bool, has_input_field: bool, has_file_upload: bool
    ) -> TCGenerationResult:
        cases: list[TestCase] = []
        idx = 1

        for case_key, scenario_tail, expected_tail in [
            ("normal", "정상 동작하는지 확인", "성공 처리됨을 확인함"),
            ("boundary", "경계값 처리가 올바른지 확인", "경계값이 정상적으로 처리됨을 확인함"),
            ("missing_required", "필수값 누락 시 안내가 노출되는지 확인", "필수값 누락 안내가 노출됨을 확인함"),
        ]:
            fixture = get_fixture(feature.name, case_key) or get_default_fixture(case_key)
            cases.append(
                TestCase(
                    tc_id=f"TC_{feature.id}_{idx:03d}",
                    major="회원관리",
                    middle=feature.name,
                    minor=feature.name,
                    scenario=f"{feature.name} {self._case_label(case_key)} 시 {scenario_tail}",
                    input_data=fixture.input_summary,
                    expected_output=expected_tail,
                    source_feature_id=feature.id,
                    source_feature_name=feature.name,
                    case_key=case_key,
                )
            )
            idx += 1

        if has_login or has_input_field:
            for case_key, scenario_text, expected_tail in [
                (
                    "sql_injection",
                    f"{feature.name} 입력 필드에 SQL Injection 구문 입력 시 차단되는지 확인",
                    "입력값이 차단되고 에러 처리됨을 확인함",
                ),
                (
                    "xss",
                    f"{feature.name} 입력 필드에 XSS 스크립트 입력 시 차단되는지 확인",
                    "스크립트가 무력화되어 차단됨을 확인함",
                ),
            ]:
                fixture = get_fixture(feature.name, case_key) or get_default_fixture(case_key)
                cases.append(
                    TestCase(
                        tc_id=f"TC_{feature.id}_{idx:03d}",
                        major="회원관리",
                        middle=feature.name,
                        minor=feature.name,
                        scenario=scenario_text,
                        input_data=fixture.input_summary,
                        expected_output=expected_tail,
                        is_negative_case=True,
                        source_feature_id=feature.id,
                        source_feature_name=feature.name,
                        case_key=case_key,
                    )
                )
                idx += 1

        if has_file_upload:
            fixture = get_fixture(feature.name, "invalid_extension") or get_default_fixture("invalid_extension")
            cases.append(
                TestCase(
                    tc_id=f"TC_{feature.id}_{idx:03d}",
                    major="회원관리",
                    middle=feature.name,
                    minor=feature.name,
                    scenario=f"{feature.name}에서 허용되지 않은 확장자 업로드 시 차단되는지 확인",
                    input_data=fixture.input_summary,
                    expected_output="확장자 제한 안내와 함께 업로드가 차단됨을 확인함",
                    is_negative_case=True,
                    source_feature_id=feature.id,
                    source_feature_name=feature.name,
                    case_key="invalid_extension",
                )
            )
            idx += 1

        return TCGenerationResult(test_cases=cases)

    @staticmethod
    def _case_label(case_key: str) -> str:
        labels = {
            "normal": "정상 입력",
            "boundary": "경계값 입력",
            "missing_required": "필수값 누락",
        }
        return labels.get(case_key, case_key)

    LOGIN_RELATED_KEYWORDS = ["로그인", "아이디", "비밀번호", "login", "id", "password"]

    async def plan_actions(self, tc: TestCase, snapshot: PageSnapshot, failure_context: str = "") -> ActionPlan:
        """
        mock 한계 고지: 실제 LLM은 시나리오 의미와 페이지 맥락을 종합적으로 추론해
        "이 페이지가 시나리오와 맞는 화면인지"까지 판단하지만, 이 mock은 단순 키워드
        매칭만 수행한다. 시나리오/기능명이 로그인 관련 키워드를 전혀 포함하지 않는데
        현재 페이지가 로그인 폼이라면, "이 페이지는 이 시나리오와 무관하다"고 보고
        보수적으로 is_confident=False를 반환해 BLOCKED로 넘긴다.
        """
        scenario_and_minor = f"{tc.scenario} {tc.minor} {tc.input_data} {tc.case_key or ''}".lower()
        page_looks_like_login = any(
            kw.lower() in el.name.lower() for el in snapshot.elements for kw in self.LOGIN_RELATED_KEYWORDS
        )
        scenario_mentions_login = (
            any(kw.lower() in scenario_and_minor for kw in self.LOGIN_RELATED_KEYWORDS)
            or any(term in scenario_and_minor for term in ("username", "password", "testuser", "passw0rd"))
        )

        if page_looks_like_login and not scenario_mentions_login:
            return ActionPlan(
                steps=[],
                is_confident=False,
                reasoning="mock: 현재 페이지는 로그인 화면으로 보이나 시나리오는 로그인과 무관함",
            )

        # mock: 요소 이름에 "아이디", "비밀번호", "로그인" 등이 포함되면
        # 단순 키워드 매칭으로 액션을 만든다 (실제 구현체는 LLM 추론으로 대체).
        # TC.input_data를 파싱해 실제 입력값을 사용한다 (하드코딩된 값을 쓰지 않음) -
        # 그래야 "필수값 누락" 같은 케이스에서 의도한 대로 빈 값/잘못된 값이 들어간다.
        parsed_inputs = self._parse_input_data(tc.input_data)
        steps: list[ActionStep] = []
        for el in snapshot.elements:
            name_lower = el.name.lower()
            if el.editable and ("아이디" in el.name or "id" in name_lower):
                value = parsed_inputs.get("아이디", "")
                steps.append(ActionStep(el.index, ActionType.FILL, value, f"'{el.name}'에 '{value}' 입력"))
            elif el.editable and ("비밀번호" in el.name or "password" in name_lower):
                value = parsed_inputs.get("비밀번호", "")
                steps.append(ActionStep(el.index, ActionType.FILL, value, f"'{el.name}'에 '{value}' 입력"))
            elif el.role == "button" and ("로그인" in el.name or "login" in name_lower):
                steps.append(ActionStep(el.index, ActionType.CLICK, None, f"'{el.name}' 클릭"))

        if not steps:
            return ActionPlan(steps=[], is_confident=False, reasoning="mock: 매칭되는 요소를 찾지 못함")
        steps.sort(key=lambda step: 1 if step.action == ActionType.CLICK else 0)
        return ActionPlan(steps=steps, is_confident=True, reasoning="mock: 키워드 매칭 + input_data 파싱")

    @staticmethod
    def _parse_input_data(input_data: str) -> dict[str, str]:
        """
        "아이디: testuser01;비밀번호: Passw0rd!23" 형태의 입력값 문자열을 파싱한다.
        "(공란)" / "(입력하지 않음)" / "(선택하지 않음)" 등은 빈 값으로 처리한다.
        실제 LLM 구현체는 이런 파싱 없이 자연어로 바로 의미를 이해해 처리한다.
        """
        result: dict[str, str] = {}
        for part in input_data.split(";"):
            if ":" not in part:
                continue
            key, _, value = part.partition(":")
            key = key.strip()
            value = value.strip()
            if value.startswith("(") and value.endswith(")"):
                value = ""
            result[key] = value
        if "아이디" not in result:
            user_match = re.search(r"(testuser\w*)", input_data, re.IGNORECASE)
            if user_match:
                result["아이디"] = user_match.group(1)
        if "비밀번호" not in result:
            password_match = re.search(r"(Passw0rd![^;\s]*)", input_data, re.IGNORECASE)
            if password_match:
                result["비밀번호"] = password_match.group(1)
        return result

    async def judge_execution_result(
        self, tc: TestCase, before: PageSnapshot, after: PageSnapshot
    ) -> ExecutionJudgement:
        """
        mock 한계 고지: 실제 LLM은 기대 출력의 의미와 실제 화면 내용을 종합적으로
        비교 판단하지만, 이 mock은 "화면 텍스트가 바뀌었는지"와 "기대 출력의 핵심
        키워드가 실제 화면에 보이는지"만 거칠게 체크한다.
        """
        text_changed = before.visible_text.strip() != after.visible_text.strip()
        url_changed = before.url != after.url

        if not text_changed and not url_changed:
            return ExecutionJudgement(TestResultStatus.FAIL, "실행 후 화면에 아무 변화도 감지되지 않음")

        # 기대 출력에서 핵심 키워드를 뽑아 실제 화면에 등장하는지 거칠게 체크
        expected_keywords = self._extract_keywords(tc.expected_output)
        after_text_lower = after.visible_text.lower()
        keyword_hit = any(kw in after_text_lower for kw in expected_keywords) if expected_keywords else True

        if keyword_hit:
            return ExecutionJudgement(
                TestResultStatus.PASS, f"화면 변화 감지 및 기대 키워드 확인됨: '{after.visible_text.strip()[:200]}'"
            )
        return ExecutionJudgement(
            TestResultStatus.FAIL,
            f"화면은 변경되었으나 기대했던 결과와 다름. 실제 화면: '{after.visible_text.strip()[:200]}'",
        )

    @staticmethod
    def _extract_keywords(expected_output: str) -> list[str]:
        """기대 출력 문장에서 판정에 쓸 핵심 단어 후보를 추출한다 (mock 전용 단순 처리)"""
        noise = {"됨을", "확인함", "이", "가", "에", "을", "를", "되어", "되고"}
        words = [w.strip(".,!?'\"") for w in expected_output.split()]
        return [w.lower() for w in words if w and w not in noise and len(w) > 1][:3]

    async def judge_popup_action(self, popup_text: str) -> str | None:
        for phrase in self.STANDARD_CLOSE_PHRASES:
            if phrase in popup_text:
                return phrase
        return None if random.random() < 0.3 else self.STANDARD_CLOSE_PHRASES[0]

    async def suggest_additional_tcs(
        self,
        tc: TestCase,
        failure_observation: str,
        snapshot: "PageSnapshot",
    ) -> AdditionalTCResult:
        # mock: 항상 빈 결과 반환
        return AdditionalTCResult(additional_tcs=[])

    async def discover_new_features(
        self,
        existing_feature_names: list[str],
        snapshot: "PageSnapshot",
        trigger_feature_name: str,
    ) -> DiscoveredFeaturesResult:
        # mock: 항상 빈 결과 반환 (무한 루프 방지)
        return DiscoveredFeaturesResult(new_features=[])

    async def analyze_failure(
        self, scenario: str, expected_output: str, actual_observation: str
    ) -> FailureAnalysis:
        summary = (
            f"시나리오 '{scenario}' 수행 결과, 기대했던 '{expected_output}' 동작이 발생하지 않음. "
            f"관찰된 실제 동작: {actual_observation}"
        )
        return FailureAnalysis(detail_summary=summary)
