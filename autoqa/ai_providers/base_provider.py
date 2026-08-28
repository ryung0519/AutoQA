"""
AI 프로바이더 공통 베이스

BaseLLMProvider: 프롬프트 작성 + JSON 파싱 공통 로직
각 프로바이더(claude/gpt/gemini): _complete() 한 메서드만 구현
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from urllib.parse import urlparse

from autoqa.core.models import (
    ActionPlan,
    ActionStep,
    ActionType,
    ExecutionJudgement,
    FeatureCategoryLevel,
    FeatureNode,
    TestCase,
    TestResultStatus,
)
from autoqa.utils.ai_client import (
    AdditionalTCResult,
    AIClient,
    DiscoveredFeaturesResult,
    FailureAnalysis,
    PageSnapshot,
    SiteExplorationResult,
    TCGenerationResult,
)
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)

# 참고문서(최대 2만 자), 지시문, JSON 출력 공간을 제외하고 페이지 본문에 할당할
# 보수적인 입력 예산. 한국어는 문자 대비 토큰 비율이 높아 128k 모델에도 여유를 둔다.
MAX_CLASSIFICATION_PAGE_CHARS = 72_000
MAX_CLASSIFICATION_TEXT_PER_PAGE = 1_200


def _snapshot_structure_key(snapshot: PageSnapshot) -> tuple:
    """URL/레코드 값이 아니라 화면의 상호작용 구조를 나타내는 비교 키."""
    def stable(value: str) -> str:
        value = value.casefold().strip()
        value = re.sub(r"\b\d+\b", "{n}", value)
        return re.sub(r"\s+", " ", value)[:120]

    elements = tuple(
        (element.role.casefold(), stable(element.name), bool(element.editable))
        for element in snapshot.elements
    )
    return elements or (stable(snapshot.title), stable(snapshot.visible_text[:500]))


def select_classification_snapshots(
    snapshots: list[PageSnapshot],
    char_budget: int = MAX_CLASSIFICATION_PAGE_CHARS,
) -> list[PageSnapshot]:
    """구조 중복을 제거하고 기능성이 높은 대표 화면을 입력 예산 내에서 고른다."""
    unique: list[tuple[int, PageSnapshot]] = []
    seen_structures: set[tuple] = set()
    for order, snapshot in enumerate(snapshots):
        structure = _snapshot_structure_key(snapshot)
        if structure in seen_structures:
            continue
        seen_structures.add(structure)
        unique.append((order, snapshot))

    action_words = (
        "login", "signin", "list", "index", "insert", "create", "add",
        "update", "edit", "detail", "view", "register", "manage",
    )

    def priority(item: tuple[int, PageSnapshot]) -> tuple[int, int, int]:
        order, snapshot = item
        path = urlparse(snapshot.url).path.casefold()
        action_score = sum(word in path for word in action_words)
        nav_score = int("[네비게이션 메뉴]" in snapshot.visible_text)
        return action_score, nav_score, min(len(snapshot.elements), 100) - order // 20

    selected: list[tuple[int, PageSnapshot]] = []
    used_chars = 0
    for item in sorted(unique, key=priority, reverse=True):
        snapshot = item[1]
        estimated = len(snapshot.url) + len(snapshot.title) + min(
            len(snapshot.visible_text), MAX_CLASSIFICATION_TEXT_PER_PAGE
        ) + 80
        if selected and used_chars + estimated > char_budget:
            continue
        selected.append(item)
        used_chars += estimated

    # 프롬프트에서 페이지 번호와 탐색 흐름이 자연스럽도록 원래 순서로 복원한다.
    selected.sort(key=lambda item: item[0])
    return [snapshot for _, snapshot in selected]


class LLMResponseParseError(Exception):
    """LLM이 돌려준 텍스트에서 기대한 JSON을 추출/파싱하지 못했을 때 발생"""


def extract_json(text: str) -> dict | list:
    """
    LLM 응답에서 JSON 블록을 추출한다.
    모델이 ```json ... ``` 코드펜스나 설명 텍스트를 덧붙이는 경우가 많으므로
    가장 바깥쪽 {} 또는 []를 찾아 파싱한다.
    """
    text = text.strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 텍스트 중간에 JSON이 섞여 있는 경우, 가장 바깥 괄호 쌍을 찾아 재시도
    for open_ch, close_ch in [("{", "}"), ("[", "]")]:
        start = text.find(open_ch)
        end = text.rfind(close_ch)
        if start != -1 and end != -1 and end > start:
            candidate = text[start : end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                continue

    raise LLMResponseParseError(f"JSON 파싱 실패. 원문: {text[:300]}")


class BaseLLMProvider(AIClient, ABC):

    def __init__(self, model: str | None = None, max_tokens: int = 2000, reference_content: str = "", form_content: str = "") -> None:
        self.model = model
        self.max_tokens = max_tokens
        self.reference_content = reference_content
        self.form_content = form_content

    @abstractmethod
    async def _complete(self, system: str, user_prompt: str) -> str:
        raise NotImplementedError

    async def _complete_json(self, system: str, user_prompt: str) -> str:
        # GPTAIClient는 response_format=json_object로 오버라이드해 잘린 JSON을 방지한다
        return await self._complete(system, user_prompt)

    async def classify_site_structure(
        self, target_url: str, page_snapshots: list[PageSnapshot]
    ) -> SiteExplorationResult:
        original_count = len(page_snapshots)
        page_snapshots = select_classification_snapshots(page_snapshots)
        logger.info(
            "[AI 분류] 페이지 정리 완료: 수집 %d개 → 대표 %d개 (본문 예산 최대 %d자)",
            original_count, len(page_snapshots), MAX_CLASSIFICATION_PAGE_CHARS,
        )

        # 전체 페이지에서 발견된 UI 메뉴 항목 집계 (중복 제거)
        all_nav_items: list[str] = []
        seen_nav: set[str] = set()
        for s in page_snapshots:
            if "[네비게이션 메뉴]" in s.visible_text:
                nav_block = s.visible_text.split("[페이지 본문]")[0]
                nav_block = nav_block.replace("[네비게이션 메뉴]", "").strip()
                for line in nav_block.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    # "[우측 x=900] 수색계획" → "수색계획"
                    text = line.split("] ", 1)[-1].strip() if "] " in line else line
                    if text and text not in seen_nav:
                        seen_nav.add(text)
                        all_nav_items.append(text)

        nav_aggregate_section = (
            "\n\n[전체 탐색에서 발견된 UI 메뉴·탭·버튼 항목 (누락 없이 기능 트리에 포함할 것)]\n"
            + "\n".join(f"- {t}" for t in all_nav_items)
        ) if all_nav_items else ""

        pages_desc = "\n\n".join(
            f"[페이지 {i+1}] url={s.url}\n제목: {s.title}\n보이는 텍스트(일부): "
            f"{s.visible_text[:MAX_CLASSIFICATION_TEXT_PER_PAGE]}"
            for i, s in enumerate(page_snapshots)
        )
        ref_section = (
            f"\n\n[참고 문서 — 도메인 용어·기능명 이해용 (구조 복사 금지)]\n{self.reference_content}"
            if self.reference_content else ""
        )
        system = (
            "당신은 웹사이트의 기능을 분류하는 QA 분석가입니다. "
            "다음 규칙을 반드시 지키세요:\n"
            "1. 기능명은 화면에서 실제 보이는 메뉴 텍스트·탭 이름·버튼명을 그대로 사용하세요 — 임의로 이름을 바꾸거나 여러 개를 하나로 합치지 마세요.\n"
            "2. 각 메뉴 항목, 탭, 서브메뉴는 개별 소분류 이상으로 분리하세요.\n"
            "3. 로그인, 로그아웃, 회원가입 등 진입·계정 기능도 반드시 포함하세요.\n"
            "4. 참고 문서가 있으면 도메인 용어(예: 수색계획, 표류경보, 모니터링)를 기능명에 활용하되, 문서 챕터 구조를 그대로 복사하지는 마세요.\n"
            "5. 하위 동작이 여러 개인 기능은 children으로 확장하세요 (깊이 제한 없음).\n"
            "6. description은 해당 기능이 하는 동작을 1~2문장으로 구체적으로 설명하세요.\n"
            "7. '기능 관리', '서비스' 같은 추상적·포괄적 이름 사용 금지 — 화면에 표시된 실제 명칭을 쓰세요.\n"
            "8. '[전체 탐색 UI 항목]' 목록의 모든 항목이 기능 트리에 포함되어야 합니다.\n"
            "다른 설명 텍스트 없이 JSON만 출력하세요."
        )
        user_prompt = f"""타겟 URL: {target_url}{nav_aggregate_section}

수집된 페이지 정보:
{pages_desc}{ref_section}

다음 JSON 형식으로만 응답하세요 (children은 깊이 제한 없이 확장 가능):
{{
  "categories": [
    {{
      "name": "대분류명 (예: 로그인/로그아웃, 지도, 수색구조, 모니터링)",
      "url": "관련 URL",
      "description": "이 대분류가 담당하는 기능 영역 설명",
      "children": [
        {{
          "name": "중분류명 (예: 지도 타입 전환, 수색계획 작성, 사고 등록)",
          "url": "관련 URL",
          "description": "중분류 기능 설명",
          "children": [
            {{
              "name": "소분류명 (예: AI 수색계획 작성, 수동 수색계획 작성, 표류경보 조회)",
              "url": "관련 URL",
              "description": "구체적인 기능 동작 설명",
              "children": []
            }}
          ]
        }}
      ]
    }}
  ]
}}"""
        raw = await self._complete_json(system, user_prompt)
        if not raw.strip():
            logger.error(
                "LLM이 빈 응답을 반환했습니다. 모델=%s, max_tokens=%d",
                self.model, self.max_tokens,
            )
            logger.error("사용된 system 프롬프트 (앞 200자): %s", system[:200])
            raise LLMResponseParseError(
                f"LLM 응답이 비어 있습니다. 모델={self.model} — "
                "config.yaml의 model 값이 올바른지, API 키가 유효한지 확인하세요."
            )
        data = extract_json(raw)
        nodes = self._parse_feature_tree(data, target_url)
        return SiteExplorationResult(nodes=nodes)

    @staticmethod
    def _parse_feature_tree(data: dict, target_url: str) -> list[FeatureNode]:
        """재귀 구조(categories + children)를 FeatureNode 트리로 변환한다."""
        level_map = [
            FeatureCategoryLevel.MAJOR,
            FeatureCategoryLevel.MIDDLE,
            FeatureCategoryLevel.MINOR,
        ]

        def parse_node(raw: dict, depth: int, parent_id: str | None) -> FeatureNode:
            level = level_map[min(depth, len(level_map) - 1)]
            node = FeatureNode(
                name=raw.get("name", "미분류"),
                level=level,
                url=raw.get("url") or target_url,
                parent_id=parent_id,
                description=raw.get("description", ""),
            )
            for child_raw in raw.get("children", []):
                node.children.append(parse_node(child_raw, depth + 1, node.id))
            return node

        # 구형 포맷(major_categories)도 자동 변환
        if "major_categories" in data:
            converted: list[dict] = []
            for m in data["major_categories"]:
                mid_children = []
                for mid in m.get("middle_categories", []):
                    min_children = [
                        {"name": mn.get("name", ""), "url": mn.get("url", ""),
                         "description": mn.get("description", ""), "children": []}
                        for mn in mid.get("minor_categories", [])
                    ]
                    mid_children.append({
                        "name": mid.get("name", ""), "url": mid.get("url", ""),
                        "description": mid.get("description", ""), "children": min_children,
                    })
                converted.append({
                    "name": m.get("name", ""), "url": m.get("url", ""),
                    "description": m.get("description", ""), "children": mid_children,
                })
            data = {"categories": converted}

        return [parse_node(r, 0, None) for r in data.get("categories", [])]

    async def generate_test_cases(
        self, feature: FeatureNode, has_login: bool, has_input_field: bool, has_file_upload: bool
    ) -> TCGenerationResult:
        system = (
            "당신은 블랙박스 QA 테스트케이스를 작성하는 전문가입니다. "
            "반드시 아래 형식 규칙을 모두 지키세요:\n"
            "1. scenario: 반드시 '~지 확인'으로 끝날 것\n"
            "2. input_data: 앱 접속부터 시작하는 실행 단계를 번호순으로 작성 — "
            "예) '1. 앱접속; 2. 상단 메뉴바 [메뉴명] 로 이동; 3. [버튼명] 버튼 클릭; 4. [필드명] 입력([값])' — "
            "JSON 객체/배열 금지, 반드시 단일 문자열, 세미콜론(;)으로 단계 구분\n"
            "3. expected_output: 반드시 '~됨을 확인함'으로 끝날 것\n"
            "4. 형식 예시 파일이 제공된 경우 그 양식을 반드시 따를 것 (참고가 아닌 필수)\n"
            "TC는 기능당 최대 5개로 제한합니다. JSON만 응답하세요."
        )
        flags = []
        if has_login:
            flags.append("로그인 관련 기능 - SQL Injection/XSS 네거티브 케이스 포함 필요")
        if has_input_field:
            flags.append("텍스트 입력 필드 존재 - SQL Injection/XSS 네거티브 케이스 포함 필요")
        if has_file_upload:
            flags.append("파일 업로드 기능 - 허용되지 않은 확장자 네거티브 케이스 포함 필요")

        ref_section = (
            f"\n\n[참고 문서 — 이 기능의 명세/업무 규칙을 TC 작성에 반영하세요]\n{self.reference_content}"
            if self.reference_content else ""
        )
        form_section = (
            f"\n\n[TC 작성 형식 — 아래 양식을 반드시 따르세요 (참고가 아닌 필수 준수)]\n{self.form_content}"
            if self.form_content else ""
        )
        precondition_section = (
            f"\n\n[사전 조건 — 이 기능을 테스트하기 전 반드시 완료해야 하는 선행 작업]\n{feature.precondition}\n"
            "시나리오에 이 선행 작업을 먼저 수행하는 내용을 포함하세요."
            if feature.precondition else ""
        )
        user_prompt = f"""기능명: {feature.name}
URL: {feature.url}
탐지된 특성: {', '.join(flags) if flags else '없음'}{precondition_section}{ref_section}{form_section}

이 기능에 대해 정상/경계값/필수값누락 케이스와, 탐지된 특성에 맞는 네거티브 케이스를
최대 5개까지 다음 JSON 형식으로만 응답하세요:
{{
  "test_cases": [
    {{
      "case_key": "normal | boundary | missing_required | sql_injection | xss | invalid_extension",
      "scenario": "~지 확인으로 끝나는 시나리오",
      "input_data": "1. 앱접속; 2. 상단 메뉴바 '[메뉴명]' 로 이동; 3. '[버튼명]' 버튼 클릭; 4. '[필드명]' 입력([값])",
      "expected_output": "~됨을 확인함으로 끝나는 기대 출력",
      "is_negative_case": false
    }}
  ]
}}"""
        raw = await self._complete_json(system, user_prompt)
        data = extract_json(raw)
        cases = self._parse_test_cases(data, feature)
        return TCGenerationResult(test_cases=cases)

    @staticmethod
    def _parse_test_cases(data: dict, feature: FeatureNode) -> list[TestCase]:
        cases: list[TestCase] = []
        for i, raw in enumerate(data.get("test_cases", []), start=1):
            input_data = raw.get("input_data", "")
            # GPT가 input_data를 dict/list로 반환하는 경우 문자열로 변환
            if isinstance(input_data, dict):
                input_data = "; ".join(f"{k}: {v}" for k, v in input_data.items())
            elif isinstance(input_data, list):
                input_data = "; ".join(str(v) for v in input_data)
            elif not isinstance(input_data, str):
                input_data = str(input_data)
            cases.append(
                TestCase(
                    tc_id=f"TC_{feature.id}_{i:03d}",
                    major=feature.name,
                    middle=feature.name,
                    minor=feature.name,
                    scenario=raw.get("scenario", ""),
                    input_data=input_data,
                    expected_output=raw.get("expected_output", ""),
                    is_negative_case=bool(raw.get("is_negative_case", False)),
                    source_feature_id=feature.id,
                    source_feature_name=feature.name,
                    case_key=raw.get("case_key"),
                    precondition=feature.precondition,
                    feature_url=feature.url,
                )
            )
        return cases

    async def plan_actions(self, tc: TestCase, snapshot: PageSnapshot, failure_context: str = "") -> ActionPlan:
        elements_desc = "\n".join(el.describe() for el in snapshot.elements)
        precondition_note = (
            f"\n\n[선행 조건] 이 시나리오를 실행하기 전에 반드시 완료해야 할 사전 작업:\n{tc.precondition}\n"
            "→ 위 선행 조건을 수행하는 단계를 action steps 맨 앞에 먼저 포함하세요."
            if tc.precondition else ""
        )
        visible_hint = ""
        if snapshot.visible_text:
            visible_hint = f"\n\n현재 페이지 가시 텍스트(메뉴·버튼명 참고용):\n{snapshot.visible_text[:2000]}"
        failure_note = (
            f"\n\n[이전 시도 실패 정보]\n{failure_context}\n"
            "→ 위 실패를 참고해 다른 요소명, 다른 접근 순서, 또는 대안 경로로 새로운 plan을 작성하세요."
            if failure_context else ""
        )

        system = (
            "당신은 웹 페이지에서 테스트 시나리오를 실행하는 QA 자동화 에이전트입니다. "
            "주어진 시나리오/입력값과 현재 페이지의 요소 목록 및 가시 텍스트를 보고 실행 계획을 세우세요. "
            "선행 조건이 있으면 그 단계를 먼저 수행하는 steps를 포함하세요. "
            "【중요 — 메뉴명 불일치】시나리오/입력값에 언급된 메뉴명(예: '사고관리', '수색구조')이 "
            "실제 UI 버튼/링크 텍스트와 다를 수 있습니다. '사고관리'같은 카테고리명은 클릭 불가한 "
            "섹션 제목일 수 있으므로, 요소 목록에서 의미상 가장 가까운 실제 버튼/링크를 대신 사용하세요. "
            "예) 시나리오에 '사고관리 메뉴로 이동' → 요소 목록의 '사고 등록'[0] 또는 '사고 목록'[1] 선택. "
            "【중요】현재 요소 목록에 이미 있는 항목은 반드시 해당 element_index 번호를 사용하세요. "
            "element_index=-1은 요소 목록에 없고 클릭 후에만 나타나는 서브메뉴·팝업 항목에만 사용하세요. "
            "이전 시도 실패 정보가 있으면 반드시 다른 요소명이나 다른 접근법을 사용하세요. "
            "steps가 하나라도 있으면 is_confident를 반드시 true로 설정하세요. "
            "steps 배열이 완전히 비어 있을 때만 is_confident를 false로 설정하세요. "
            "JSON만 응답하세요."
        )
        user_prompt = f"""시나리오: {tc.scenario}
입력값: {tc.input_data}
기대 출력: {tc.expected_output}{precondition_note}{failure_note}

현재 페이지 URL: {snapshot.url}
현재 페이지 요소 목록 (index 번호로 참조):
{elements_desc if elements_desc else "(요소 없음 — 아래 가시 텍스트를 참고하세요)"}{visible_hint}

다음 JSON 형식으로만 응답하세요:
{{
  "is_confident": true,
  "reasoning": "판단 근거",
  "steps": [
    {{"element_index": 2, "element_name": "사고관리", "action": "click", "value": null, "description": "사고관리 메뉴 클릭"}},
    {{"element_index": -1, "element_name": "사고 등록", "action": "click", "value": null, "description": "사고 등록 서브메뉴 클릭"}},
    {{"element_index": 3, "element_name": "사고명", "action": "fill", "value": "입력할 값", "description": "사고명 입력"}}
  ]
}}
규칙:
- action은 click, fill, select_option, set_files, check, press 중 하나
- 현재 요소 목록에 있는 항목: element_index에 해당 번호, element_name에 그 항목 이름
- 클릭 후 나타날 서브메뉴·팝업 안 항목: element_index를 -1, element_name에 예상 텍스트
- element_name은 항상 채우세요 (요소 이름 또는 버튼 텍스트)"""
        raw = await self._complete_json(system, user_prompt)
        data = extract_json(raw)
        return self._parse_action_plan(data)

    # AI가 반환하는 비표준 액션 타입 → 표준 타입으로 매핑 (None이면 스킵)
    _ACTION_ALIASES: dict[str, ActionType | None] = {
        "navigate": ActionType.CLICK,
        "visit": ActionType.CLICK,
        "verify": None,
        "verify_text": None,
        "verify_options": None,
        "inspect": None,
        "validate": None,
        "assert_invisible": None,
        "wait": None,
        "wait_for_update": None,
        "scroll_wheel": None,
        "wheel": None,
        "drag_and_wheel": None,
        "adjust_zoom": None,
    }

    @classmethod
    def _parse_action_plan(cls, data: dict) -> ActionPlan:
        steps: list[ActionStep] = []
        for s in data.get("steps", []):
            raw_action = s.get("action", "")
            try:
                action = ActionType(raw_action)
            except ValueError:
                mapped = cls._ACTION_ALIASES.get(raw_action)
                if mapped is None:
                    logger.debug("[ActionType 스킵] '%s' — 지원하지 않는 액션 타입", raw_action)
                    continue
                action = mapped
            steps.append(ActionStep(
                element_index=int(s.get("element_index", -1)),
                action=action,
                value=s.get("value"),
                description=s.get("description", ""),
                element_name=s.get("element_name", ""),
            ))
        default_confident = len(steps) > 0
        return ActionPlan(
            steps=steps,
            is_confident=bool(data.get("is_confident", default_confident)),
            reasoning=data.get("reasoning", ""),
        )

    async def judge_execution_result(
        self, tc: TestCase, before: PageSnapshot, after: PageSnapshot
    ) -> ExecutionJudgement:
        system = (
            "당신은 QA 테스트 결과를 판정하는 전문가입니다. "
            "실행 전/후 페이지 상태를 비교해 기대 출력이 충족되었는지 PASS/FAIL을 판정하세요. "
            "JSON만 응답하세요."
        )
        user_prompt = f"""시나리오: {tc.scenario}
기대 출력: {tc.expected_output}

[실행 전] URL: {before.url}
보이는 텍스트(일부): {before.visible_text[:500]}

[실행 후] URL: {after.url}
보이는 텍스트(일부): {after.visible_text[:500]}

다음 JSON 형식으로만 응답하세요:
{{"status": "P 또는 F", "observation": "실제 관찰된 상태에 대한 구체적 서술", "confidence": 0.9}}"""
        raw = await self._complete_json(system, user_prompt)
        data = extract_json(raw)
        status = TestResultStatus.PASS if data.get("status") == "P" else TestResultStatus.FAIL
        return ExecutionJudgement(
            status=status,
            observation=data.get("observation", ""),
            confidence=float(data.get("confidence", 0.5)),
        )

    async def judge_popup_action(self, popup_text: str) -> str | None:
        system = (
            "주어진 팝업 텍스트에서 닫기 동작에 해당하는 버튼 문구(X, 닫기, Close, 취소 등)를 찾으세요. "
            "JSON만 응답하세요."
        )
        user_prompt = f"""팝업 텍스트: {popup_text}

다음 JSON 형식으로만 응답하세요:
{{"close_phrase": "찾은 문구 또는 null"}}"""
        raw = await self._complete_json(system, user_prompt)
        data = extract_json(raw)
        return data.get("close_phrase") or None



    async def suggest_additional_tcs(
        self,
        tc: TestCase,
        failure_observation: str,
        snapshot: PageSnapshot,
    ) -> AdditionalTCResult:
        system = (
            "당신은 QA 전문가입니다. TC가 실패했을 때 그 원인을 더 깊이 파악하거나 "
            "관련된 추가 결함을 탐지하기 위해 추가 TC가 필요한지 판단하세요. "
            "명확히 필요한 경우에만 최대 2개를 제안하고, 불필요하면 빈 배열을 반환하세요. "
            "input_data는 반드시 문자열로 작성하세요. JSON만 응답하세요."
        )
        user_prompt = f"""실패한 TC 정보:
- TC ID: {tc.tc_id}
- 기능명: {tc.minor}
- 시나리오: {tc.scenario}
- 입력값: {tc.input_data}
- 기대 출력: {tc.expected_output}
- 실제 관찰 결과: {failure_observation}

현재 페이지 URL: {snapshot.url}
페이지 텍스트(일부): {snapshot.visible_text[:400]}

이 실패를 더 깊이 파악하거나 관련 결함을 탐지하기 위해 추가 TC가 필요한가요?
추가가 필요 없으면: {{"needs_more": false, "additional_tcs": []}}
필요하면 (최대 2개):
{{
  "needs_more": true,
  "reasoning": "추가 TC가 필요한 이유",
  "additional_tcs": [
    {{
      "scenario": "~지 확인으로 끝나는 시나리오",
      "input_data": "1. 로그인; 2. [화면/버튼]; 3. [입력](필드명: 값) 형식의 단계 문자열",
      "expected_output": "~됨을 확인함으로 끝나는 기대 출력",
      "is_negative_case": false
    }}
  ]
}}"""

        try:
            raw = await self._complete_json(system, user_prompt)
            if not raw.strip():
                return AdditionalTCResult(additional_tcs=[])
            data = extract_json(raw)
        except Exception:  # noqa: BLE001
            return AdditionalTCResult(additional_tcs=[])

        if not data.get("needs_more"):
            return AdditionalTCResult(additional_tcs=[])

        cases: list[TestCase] = []
        for i, raw_tc in enumerate(data.get("additional_tcs", [])[:2], start=1):
            input_data = raw_tc.get("input_data", "")
            if isinstance(input_data, dict):
                input_data = "; ".join(f"{k}: {v}" for k, v in input_data.items())
            cases.append(TestCase(
                tc_id=f"{tc.tc_id}_aug{i:02d}",
                major=tc.major,
                middle=tc.middle,
                minor=tc.minor,
                scenario=raw_tc.get("scenario", ""),
                input_data=str(input_data),
                expected_output=raw_tc.get("expected_output", ""),
                is_negative_case=bool(raw_tc.get("is_negative_case", False)),
                source_feature_id=tc.source_feature_id,
                source_feature_name=tc.source_feature_name,
                case_key="augmented",
            ))
        if cases:
            logger.info("[추가TC] TC=%s FAIL → 추가 TC %d건 제안: %s", tc.tc_id, len(cases), data.get("reasoning", ""))
        return AdditionalTCResult(additional_tcs=cases)



    async def discover_new_features(
        self,
        existing_feature_names: list[str],
        snapshot: PageSnapshot,
        trigger_feature_name: str,
    ) -> DiscoveredFeaturesResult:
        existing_list = "\n".join(f"- {name}" for name in existing_feature_names) or "(없음)"
        system = (
            "당신은 웹 QA 분석가입니다. TC 실행 후 페이지를 보고 "
            "기존 목록에 없는 새로운 테스트 대상 기능이 생겼는지만 판단하세요. "
            "JSON만 응답하세요."
        )
        user_prompt = f"""방금 실행한 TC의 기능명: {trigger_feature_name}

TC 실행 후 현재 페이지:
URL: {snapshot.url}
페이지 텍스트(일부): {snapshot.visible_text[:600]}

이미 TC가 있는 기능 목록 (중복 발견 금지):
{existing_list}

현재 페이지에서 위 목록에 없는 새로운 테스트 대상 기능이 보이나요?
예시 판단 기준:
  - 데이터 등록 후 목록에 수정/삭제 버튼이 새로 나타난 경우 → 새 기능
  - 이미 기존 목록에 있는 기능과 동일한 기능 → 제외
  - 일반적인 내비게이션 링크(메뉴 이동) → 제외

다음 JSON 형식으로만 응답하세요:
{{
  "has_new_features": true,
  "new_features": [
    {{
      "name": "기능명 (간결하게)",
      "url": "관련 URL",
      "description": "어떤 동작을 수행하는 기능인지 1문장 설명"
    }}
  ]
}}
새로운 기능이 없으면: {{"has_new_features": false, "new_features": []}}"""

        try:
            raw = await self._complete_json(system, user_prompt)
            if not raw.strip():
                return DiscoveredFeaturesResult(new_features=[])
            data = extract_json(raw)
        except Exception:  # noqa: BLE001
            return DiscoveredFeaturesResult(new_features=[])

        if not data.get("has_new_features"):
            return DiscoveredFeaturesResult(new_features=[])

        features: list[FeatureNode] = []
        for raw_f in data.get("new_features", []):
            name = raw_f.get("name", "").strip()
            if not name or name in existing_feature_names:
                continue
            features.append(FeatureNode(
                name=name,
                level=FeatureCategoryLevel.MINOR,
                url=raw_f.get("url") or snapshot.url,
                description=raw_f.get("description", ""),
            ))
        return DiscoveredFeaturesResult(new_features=features)



    async def analyze_failure(
        self, scenario: str, expected_output: str, actual_observation: str
    ) -> FailureAnalysis:
        system = "당신은 QA 결함 리포트를 작성하는 전문가입니다. 한국어 서술형 문장으로만 답하세요 (JSON 아님)."
        user_prompt = f"""시나리오: {scenario}
기대 출력: {expected_output}
실제 관찰: {actual_observation}

위 정보를 바탕으로, 다음 두 가지를 포함해 2~3문장의 서술형으로 작성하세요:
1. 실제로 어떤 결과가 화면에 나타났는지 (구체적 관찰 사실)
2. 기대 결과와 어떻게 다른지 (불일치 내용)"""
        text = await self._complete(system, user_prompt)
        return FailureAnalysis(detail_summary=text.strip())
