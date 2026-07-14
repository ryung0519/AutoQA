"""
AutoQA-Tree 핵심 데이터 모델

기획서의 모든 단계(1~5단계)에서 공통으로 사용하는 데이터 구조를 정의한다.
이 파일을 단일 진실 공급원(Single Source of Truth)으로 삼아
오케스트레이터와 각 모듈이 동일한 타입을 주고받도록 한다.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


# ──────────────────────────────────────────────────────────────────────
# 공통 Enum
# ──────────────────────────────────────────────────────────────────────

class WorkflowStage(str, Enum):
    """기획서의 6개 박스(1~6단계)에 대응하는 워크플로우 단계"""
    TREE_EXPLORATION = "tree_exploration"          # 1단계: 메뉴 트리 탐색
    FEATURE_LIST_REVIEW = "feature_list_review"    # ★ 인간 개입: 기능 리스트 검수
    TC_GENERATION = "tc_generation"                 # 2단계: 동적 필터링 & TC 생성
    CROSS_SESSION_EXECUTION = "cross_session_execution"  # 3단계: 크로스 세션 실행
    REPORTING = "reporting"                         # 4단계: 결과 리포팅
    HIR_BATCH_LEARNING = "hir_batch_learning"        # 5단계: 배치형 원격 제어 & 학습
    COMPLETED = "completed"
    FAILED = "failed"


class FeatureCategoryLevel(str, Enum):
    """대분류 / 중분류 / 소분류"""
    MAJOR = "major"        # 대분류
    MIDDLE = "middle"      # 중분류
    MINOR = "minor"        # 소분류


class TestResultStatus(str, Enum):
    PASS = "P"
    FAIL = "F"
    BLOCKED = "BLOCKED"     # 팝업 등으로 인해 패스(보류)된 케이스 -> 5단계 HIR 대상
    NOT_RUN = "NOT_RUN"


class PopupResolution(str, Enum):
    """3단계 돌발 팝업 처리 결과"""
    CLOSED_BY_STANDARD_PHRASE = "closed_by_standard_phrase"  # X, 닫기 등으로 자동 닫음
    FAILED_AND_SKIPPED = "failed_and_skipped"                  # 실패 처리 후 다음 메뉴로 패스


# ──────────────────────────────────────────────────────────────────────
# 1단계: 메뉴 트리 탐색 / 기능 리스트
# ──────────────────────────────────────────────────────────────────────

@dataclass
class FeatureNode:
    """기능 리스트의 단일 노드 (대/중/소분류 트리의 한 노드)"""
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = ""
    level: FeatureCategoryLevel = FeatureCategoryLevel.MINOR
    url: Optional[str] = None
    parent_id: Optional[str] = None
    children: list["FeatureNode"] = field(default_factory=list)
    description: str = ""           # AI가 요약한 기능 설명 (Excel 설명 컬럼에 출력)

    # ★ 인간 개입 포인트에서 사용되는 메타데이터
    precondition: str = ""           # 이 기능을 테스트하기 전 선행 조건 (예: "사고 등록 완료 후 접근")

    # ★ 인간 개입 포인트에서 사용되는 메타데이터
    is_deleted: bool = False        # 질문자가 "필요 없는 기능"으로 삭제 표시
    is_human_edited: bool = False   # 명칭이 수정되었는지 여부
    original_name: Optional[str] = None  # 수정 전 원래 이름 (감사 로그용)

    def rename(self, new_name: str) -> None:
        if not self.is_human_edited:
            self.original_name = self.name
        self.name = new_name
        self.is_human_edited = True

    def mark_deleted(self) -> None:
        self.is_deleted = True

    def flatten(self) -> list["FeatureNode"]:
        """자신을 포함해 하위 트리를 1차원 리스트로 펼친다 (삭제된 노드 제외)"""
        result = [] if self.is_deleted else [self]
        for child in self.children:
            if not child.is_deleted:
                result.extend(child.flatten())
        return result

    def flatten_leaves(self) -> list["FeatureNode"]:
        """
        삭제되지 않은 leaf 노드(자식이 하나도 없는 노드)만 모아서 반환한다.
        대분류/중분류처럼 자식을 가진 중간 노드는 결과에서 제외된다.
        """
        if self.is_deleted:
            return []
        active_children = [c for c in self.children if not c.is_deleted]
        if not active_children:
            return [self]
        result: list[FeatureNode] = []
        for child in active_children:
            result.extend(child.flatten_leaves())
        return result


@dataclass
class FeatureTree:
    """1단계 산출물: 사이트 전체 기능 트리"""
    target_url: str = ""
    root_nodes: list[FeatureNode] = field(default_factory=list)
    extracted_at: datetime = field(default_factory=datetime.now)
    is_reviewed_by_human: bool = False  # ★ 인간 검수 완료 플래그

    def all_active_leaf_features(self) -> list[FeatureNode]:
        """
        삭제되지 않은 leaf 노드(자식이 없는 실제 동작 단위)만 평탄화하여 반환한다.
        대분류/중분류처럼 하위에 자식을 가진 노드는 TC 생성 대상에서 제외한다 -
        TC는 실제로 클릭/입력이 일어나는 최하위 기능(소분류) 기준으로 만들어야
        재현 경로가 의미를 가지기 때문이다.
        """
        result: list[FeatureNode] = []
        for root in self.root_nodes:
            result.extend(root.flatten_leaves())
        return result

    def leaf_features_with_hierarchy(self) -> list[tuple["FeatureNode", list["FeatureNode"]]]:
        """
        삭제되지 않은 leaf 노드와 그 조상 목록 쌍을 반환한다.
        반환값: [(leaf, [루트→leaf 직전 조상 순]), ...]
        대/중/소분류 명칭 추출에 사용한다.
        """
        result: list[tuple[FeatureNode, list[FeatureNode]]] = []

        def recurse(node: "FeatureNode", ancestors: list["FeatureNode"]) -> None:
            if node.is_deleted:
                return
            active_children = [c for c in node.children if not c.is_deleted]
            if not active_children:
                result.append((node, list(ancestors)))
            else:
                for child in active_children:
                    recurse(child, ancestors + [node])

        for root in self.root_nodes:
            recurse(root, [])
        return result


# ──────────────────────────────────────────────────────────────────────
# 2단계: 테스트케이스(TC)
# ──────────────────────────────────────────────────────────────────────

@dataclass
class TestCase:
    """
    엑셀 네이티브 TC 한 행에 대응.
    컬럼 순서: 대분류 | 중분류 | 소분류 | TC_ID | 테스트 시나리오 | 입력 | 기대 출력
    """
    tc_id: str
    major: str
    middle: str
    minor: str
    scenario: str          # "~지 확인" 어미 규칙 준수
    input_data: str        # '입력' 컬럼에 들어갈 핵심 입력값 요약
    expected_output: str   # "~됨을 확인함" 어미 규칙 준수
    is_negative_case: bool = False   # SQL Injection / XSS 등 네거티브 TC 여부
    source_feature_id: Optional[str] = None
    source_feature_name: Optional[str] = None
    case_key: Optional[str] = None  # "normal" / "boundary" / "missing_required" / "sql_injection" / "xss" / "invalid_extension"
    precondition: str = ""           # TC 실행 전 완료되어야 할 선행 조건 (FeatureNode에서 전파)
    feature_url: Optional[str] = None  # 이 TC의 기능이 위치한 URL — 실행 전 직접 이동에 사용

    LINE_BREAK_DELIMITER = ";"  # 기획서 규칙: 셀 내 줄바꿈은 세미콜론으로 처리

    def join_lines(self, lines: list[str]) -> str:
        return self.LINE_BREAK_DELIMITER.join(lines)

    def to_row(self) -> list[str]:
        return [
            self.major,
            self.middle,
            self.minor,
            self.tc_id,
            self.scenario,
            self.input_data,
            self.expected_output,
        ]


EXCEL_HEADER = ["대분류", "중분류", "소분류", "TC_ID", "테스트 시나리오", "입력", "기대 출력"]


# ──────────────────────────────────────────────────────────────────────
# 3단계: 크로스 세션 실행 / 팝업 처리
# ──────────────────────────────────────────────────────────────────────

@dataclass
class SessionContext:
    """독립된 브라우저 컨텍스트 1개 (예: 관리자 창 또는 일반 유저 창)"""
    name: str                      # 예: "admin", "user"
    role_description: str = ""
    username: Optional[str] = None  # 자동 로그인에 사용할 계정 아이디 (없으면 로그인 시도 안 함)
    password: Optional[str] = None


@dataclass
class PopupEvent:
    """3단계 돌발 팝업 처리 기록"""
    detected_at: datetime = field(default_factory=datetime.now)
    matched_phrase: Optional[str] = None     # "X", "닫기" 등 매칭된 상용 구문
    resolution: PopupResolution = PopupResolution.FAILED_AND_SKIPPED


@dataclass
class EphemeralDataRecord:
    """자가 완결형 데이터 수명 주기 추적용 - 테스트 중 생성한 데이터만 기록"""
    record_id: str
    created_in_tc: str             # 생성 트리거가 된 TC_ID
    cleanup_done: bool = False


# ──────────────────────────────────────────────────────────────────────
# 3단계 (실제 실행): 페이지 요소 인식 / AI 액션 플래닝
# ──────────────────────────────────────────────────────────────────────

@dataclass
class PageElement:
    """
    Playwright 접근성 트리(accessibility tree)에서 추출한 단일 상호작용 가능 요소.
    AI에게 "이 중 무엇을 조작해야 하는지" 물어볼 때 사용하는 표준화된 표현.
    """
    index: int              # AI가 참조할 때 쓰는 번호 (0부터)
    role: str               # 예: "button", "textbox", "link", "checkbox"
    name: str               # 접근성 트리의 accessible name (버튼/라벨 텍스트)
    editable: bool = False  # textbox/combobox 등 값을 입력할 수 있는지 여부

    def describe(self) -> str:
        return f"[{self.index}] role={self.role} name='{self.name}'"


class ActionType(str, Enum):
    CLICK = "click"
    FILL = "fill"            # 텍스트 입력
    SELECT_OPTION = "select_option"
    SET_FILES = "set_files"  # 파일 업로드 input에 파일 지정
    CHECK = "check"
    PRESS = "press"          # 키보드 입력 (Enter 등)


@dataclass
class ActionStep:
    """AI가 계획한 단일 실행 액션 (PageElement.index를 참조)"""
    element_index: int
    action: ActionType
    value: Optional[str] = None     # FILL/SELECT_OPTION/SET_FILES/PRESS에 필요한 값
    description: str = ""           # 사람이 읽을 수 있는 설명 (재현 경로용)
    element_name: str = ""          # 동적 요소 텍스트 (element_index=-1 시 get_by_text 대상)

    def render(self, step_no: int) -> str:
        if self.action == ActionType.FILL and self.value is not None:
            return f"{step_no}.{self.description} ('{self.value}' 입력)"
        if self.action == ActionType.SELECT_OPTION and self.value is not None:
            return f"{step_no}.{self.description} ('{self.value}' 선택)"
        return f"{step_no}.{self.description or self.action.value}"


@dataclass
class ActionPlan:
    """
    AI가 'TC 시나리오 + 현재 페이지 요소 목록'을 보고 만든 실행 계획.
    is_confident=False면 AI가 매칭에 확신이 없다는 뜻이며,
    이 경우 실행기는 클릭을 시도하지 않고 즉시 BLOCKED 처리해 5단계(HIR)로 넘긴다.
    """
    steps: list[ActionStep] = field(default_factory=list)
    is_confident: bool = True
    reasoning: str = ""              # AI의 판단 근거 (디버깅/로그용)


@dataclass
class ExecutionJudgement:
    """액션 실행 후 AI가 내리는 PASS/FAIL 판정"""
    status: TestResultStatus
    observation: str        # 실행 후 관찰된 실제 상태에 대한 서술
    confidence: float = 1.0


# ──────────────────────────────────────────────────────────────────────
# 4단계: 테스트 결과 / 리포팅
# ──────────────────────────────────────────────────────────────────────

@dataclass
class TestResult:
    tc: TestCase
    status: TestResultStatus = TestResultStatus.NOT_RUN
    detail_summary: Optional[str] = None   # F일 때만 AI가 작성하는 비동작 맥락 서술
    reproduction_path: list[str] = field(default_factory=list)  # 번호가 매겨진 UI 액션 문장들
    popup_event: Optional[PopupEvent] = None
    executed_at: Optional[datetime] = None
    screenshot_before: Optional[str] = None  # TC 실행 전 스크린샷 경로
    screenshot_after: Optional[str] = None   # TC 실행 후 스크린샷 경로

    def record_step(self, step: "ActionStep") -> None:
        step_no = len(self.reproduction_path) + 1
        self.reproduction_path.append(step.render(step_no))

    def reproduction_path_text(self) -> str:
        """재현 경로를 사람이 그대로 따라갈 수 있도록 상세 텍스트로 직렬화"""
        return " → ".join(self.reproduction_path)

    def needs_detail_summary(self) -> bool:
        return self.status == TestResultStatus.FAIL


# ──────────────────────────────────────────────────────────────────────
# 5단계: HIR (Human-in-the-loop Remote control) / URL 귀속형 학습
# ──────────────────────────────────────────────────────────────────────

@dataclass
class BlockedTask:
    """길을 잃었거나 팝업으로 보류된 과제 (HIR 대상)"""
    test_result: TestResult
    learned_url: str
    blocked_reason: str = ""


@dataclass
class LearnedPath:
    """
    질문자가 알려준 클릭 경로 기억.
    Rule: if (current_test_url == learned_url) -> Keep_Memory() else -> Reset_Memory()
    """
    url: str
    click_path: list[str]
    learned_at: datetime = field(default_factory=datetime.now)

    def is_valid_for(self, current_url: str) -> bool:
        """URL 귀속형 휘발성 학습 규칙의 핵심 판정 로직"""
        return self.url == current_url


@dataclass
class WorkflowContext:
    """오케스트레이터가 단계 간 전달하는 누적 컨텍스트"""
    target_url: str
    stage: WorkflowStage = WorkflowStage.TREE_EXPLORATION
    feature_tree: Optional[FeatureTree] = None
    test_cases: list[TestCase] = field(default_factory=list)
    test_results: list[TestResult] = field(default_factory=list)
    blocked_tasks: list[BlockedTask] = field(default_factory=list)
    excel_output_path: Optional[str] = None
