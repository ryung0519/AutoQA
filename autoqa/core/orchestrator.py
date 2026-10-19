"""
AutoQA-Tree 워크플로우 오케스트레이터

기획서의 전체 워크플로우를 그대로 코드로 옮긴 핵심 모듈:

    [1. 메뉴 트리 탐색] -> [2. 기능 리스트 생성] -> [★ 3. 인간 검수 및 수정]
                                                            v
    [6. 배치형 원격 제어/학습] <- [5. 크로스 세션 실행] <- [4. 동적 필터링 & TC 생성]

(기획서의 "2. 기능 리스트 생성"과 "3. 인간 검수"는 본 구현에서 각각
 WorkflowStage.TREE_EXPLORATION / FEATURE_LIST_REVIEW 로 세분화되어 있다.)

이 오케스트레이터는 각 모듈(TreeExplorer, TCGenerator, CrossSessionRunner,
ExcelReporter, HIRAgent)을 직접 구현하지 않고 "지휘"만 한다 - 단일 책임 원칙.
"""

from __future__ import annotations

import dataclasses
from autoqa.config_loader import ExplorationStart
import json
from pathlib import Path
from typing import Awaitable, Callable

from autoqa.core.models import (
    BlockedTask,
    FeatureCategoryLevel,
    FeatureNode,
    FeatureTree,
    SessionContext,
    TestCase,
    TestResult,
    WorkflowContext,
    WorkflowStage,
)
from autoqa.modules.cross_session_runner import CrossSessionRunner
from autoqa.modules.excel_reporter import ExcelReporter
from autoqa.modules.hir_agent import HIRAgent
from autoqa.modules.tc_generator import TCGenerator
from autoqa.modules.excel_reporter import export_feature_list_excel
from autoqa.modules.tree_explorer import HumanReviewRequiredError, TreeExplorer
from autoqa.storage.feature_tree_store import save_feature_tree
from autoqa.storage.memory_store import UrlBoundMemoryStore
from autoqa.utils.ai_client import AIClient
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)

# TC 실행 중 신규 기능이 발견될 때 추가로 탐색할 최대 라운드 수.
# 1라운드: 초기 TC 실행 → PASS 후 신규 기능 발견 → 2라운드: 신규 TC 실행 → ...
MAX_DISCOVERY_ROUNDS = 5

# 1단계 후 ★ 인간 검수 게이트웨이에서 UI 레이어가 제공해야 하는 콜백 시그니처.
# FeatureTree를 보여주고, 질문자의 삭제/수정 결과를 반영한 FeatureTree를 돌려받는다.
FeatureListReviewCallback = Callable[[FeatureTree], Awaitable[FeatureTree]]

# 5단계 보류 과제 발생 시 원격 제어 팝업을 띄우는 콜백 시그니처 (hir_agent.RemoteControlPrompt와 동일 계약)
RemoteControlCallback = Callable[[BlockedTask], Awaitable[list[str]]]


class AutoQATreeOrchestrator:
    """
    전체 워크플로우의 골격(Facade).

    사용 예:
        orchestrator = AutoQATreeOrchestrator(ai_client=MockAIClient())
        report_path = await orchestrator.run_full_pipeline(
            target_url="https://example.com",
            on_feature_list_review=my_review_ui_handler,
            on_remote_control_needed=my_remote_control_ui_handler,
        )
    """

    def __init__(
        self,
        ai_client: AIClient,
        memory_store: UrlBoundMemoryStore | None = None,
        headless_browser: bool = True,
        sessions: list[SessionContext] | None = None,
        exploration_start: ExplorationStart | None = None,
    ) -> None:
        self._ai_client = ai_client
        self._memory_store = memory_store or UrlBoundMemoryStore()

        # 탐색 단계(1단계) 로그인에 쓸 세션: user 세션 또는 첫 번째 세션 사용
        crawl_session = next(
            (s for s in (sessions or []) if s.name == "user"),
            (sessions[0] if sessions else None),
        )
        self.tree_explorer = TreeExplorer(
            ai_client, headless=headless_browser, session=crawl_session,
            exploration_start=exploration_start,
        )
        self.tc_generator = TCGenerator(ai_client)
        self.cross_session_runner = CrossSessionRunner(ai_client, headless=headless_browser)
        self.excel_reporter = ExcelReporter()
        self.hir_agent = HIRAgent(self._memory_store)

    async def run_full_pipeline(
        self,
        target_url: str,
        on_feature_list_review: FeatureListReviewCallback,
        on_remote_control_needed: RemoteControlCallback,
        output_excel_path: str = "/mnt/user-data/outputs/autoqa_report.xlsx",
        sessions: list[SessionContext] | None = None,
    ) -> WorkflowContext:
        """
        전체 1~6단계를 한 프로세스 안에서 순서대로 실행한다 (탐색~검수~실행이 끊기지 않음).
        URL별로 탐색/검수와 TC생성~리포트를 별도 실행으로 나누고 싶다면
        run_exploration_phase()와 run_test_phase()를 각각 사용하라.

        sessions: 자동 로그인에 사용할 계정 정보를 담은 세션 목록.
                  None이면 비로그인 상태(또는 CrossSessionRunner의 기본 세션)로 진행한다.
        """
        ctx = WorkflowContext(target_url=target_url)

        try:
            ctx.feature_tree = await self.run_exploration_phase(target_url, on_feature_list_review)
            ctx = await self.run_test_phase(
                ctx.feature_tree, on_remote_control_needed, output_excel_path, sessions
            )
        except HumanReviewRequiredError:
            ctx.stage = WorkflowStage.FEATURE_LIST_REVIEW
            logger.warning("인간 검수가 완료되지 않아 파이프라인이 중단되었습니다.")
            raise
        except Exception:
            ctx.stage = WorkflowStage.FAILED
            logger.exception("파이프라인 실행 중 오류 발생")
            raise

        return ctx

    # ── 1단계 전용 진입점: 탐색 + 인간 검수만 수행 ───────────────────

    async def run_exploration_phase(
        self,
        target_url: str,
        on_feature_list_review: FeatureListReviewCallback,
    ) -> FeatureTree:
        """
        1_explore.py에서 사용하는 진입점.
        실제 사이트를 크롤링해 기능 트리를 만들고, 인간 검수까지 마친
        FeatureTree를 반환한다 (검수 완료 플래그가 세워진 상태).
        이 결과를 호출자가 feature_tree_store로 파일에 저장하면,
        2_run_tests.py가 나중에 별도 프로세스에서 이어받을 수 있다.
        """
        tree = await self._stage_1_tree_exploration(target_url)
        tree = await self._stage_2_human_review(tree, on_feature_list_review)
        return tree

    # ── 2단계 전용 진입점: 검수된 트리를 받아 TC생성~리포트~HIR까지 수행 ──

    async def run_test_phase(
        self,
        feature_tree: FeatureTree,
        on_remote_control_needed: RemoteControlCallback,
        output_excel_path: str = "/mnt/user-data/outputs/autoqa_report.xlsx",
        sessions: list[SessionContext] | None = None,
        initial_test_cases: list[TestCase] | None = None,
    ) -> WorkflowContext:
        """
        2_run_tests.py에서 사용하는 진입점.
        이미 검수가 끝난 FeatureTree(파일에서 로드한 결과 등)를 받아
        TC 생성(2단계) -> 크로스 세션 실행(3단계) -> 리포팅(4단계) -> HIR(5단계)까지 진행한다.
        feature_tree.is_reviewed_by_human이 False이면 즉시 HumanReviewRequiredError를 낸다.
        """
        target_url = feature_tree.target_url
        ctx = WorkflowContext(target_url=target_url, feature_tree=feature_tree)

        self.tree_explorer.ensure_reviewed(feature_tree)

        # ── URL 변경 감지 -> 5단계 학습 메모리 리셋 규칙 선제 적용 ──────
        reset_count = self.hir_agent.on_target_url_changed(target_url)
        if reset_count:
            logger.info("타겟 URL 변경 감지: 과거 학습 기억 %d건 리셋됨", reset_count)

        _tc_save_path = Path(output_excel_path).parent / "test_cases.json"

        try:
            if initial_test_cases is not None:
                ctx.stage = WorkflowStage.TC_GENERATION
                ctx.test_cases = list(initial_test_cases)
                logger.info("[2단계] TC 생성 건너뜀 — 기존 TC %d건 재사용", len(ctx.test_cases))
            else:
                ctx.stage = WorkflowStage.TC_GENERATION
                initial_tcs = await self._stage_3_tc_generation(feature_tree)
                ctx.test_cases = list(initial_tcs)
                # 다음 실행에서 재사용할 수 있도록 저장
                _tc_save_path.parent.mkdir(parents=True, exist_ok=True)
                _tc_save_path.write_text(
                    json.dumps([dataclasses.asdict(tc) for tc in ctx.test_cases], ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                logger.info("[2단계] TC %d건 저장: %s", len(ctx.test_cases), _tc_save_path)

            # ── 동적 발견 루프 ───────────────────────────────────────────
            # 매 라운드: TC 실행 → PASS 후 신규 기능 탐색 → 신규 TC 생성 → 반복
            # MAX_DISCOVERY_ROUNDS 초과 시 탐색 중단 (무한 루프 방지)
            ctx.stage = WorkflowStage.CROSS_SESSION_EXECUTION
            known_names: set[str] = {f.name for f in feature_tree.all_active_leaf_features()}
            current_batch = ctx.test_cases
            all_results: list[TestResult] = []

            for round_num in range(MAX_DISCOVERY_ROUNDS + 1):
                logger.info(
                    "[실행 라운드 %d/%d] TC %d건 실행 시작",
                    round_num + 1, MAX_DISCOVERY_ROUNDS + 1, len(current_batch),
                )
                results, new_features, additional_tcs = await self._stage_4_cross_session_execution(
                    target_url, current_batch, sessions, known_names
                )
                all_results.extend(results)

                has_next = bool(new_features or additional_tcs)
                if not has_next or round_num >= MAX_DISCOVERY_ROUNDS:
                    if has_next and round_num >= MAX_DISCOVERY_ROUNDS:
                        logger.info(
                            "[동적 발견] 최대 라운드(%d) 도달 — 미처리 항목은 다음 실행 시 반영 가능",
                            MAX_DISCOVERY_ROUNDS,
                        )
                    break

                current_batch = []

                # 신규 기능을 feature_tree에 추가
                if new_features:
                    discovery_root = FeatureNode(
                        name=f"동적 발견 기능 (라운드 {round_num + 1})",
                        level=FeatureCategoryLevel.MAJOR,
                        url=target_url,
                        description="TC 실행 중 새로 나타난 기능 — 자동 추가됨",
                    )
                    for feat in new_features:
                        feat.parent_id = discovery_root.id
                        discovery_root.children.append(feat)
                    feature_tree.root_nodes.append(discovery_root)
                    new_feature_tcs = await self._stage_3_tc_generation_for_features(new_features)
                    current_batch.extend(new_feature_tcs)
                    ctx.test_cases.extend(new_feature_tcs)
                    known_names.update(f.name for f in new_features)

                    save_feature_tree(feature_tree)
                    from autoqa.config_loader import DEFAULT_OUTPUT_EXCEL_PATH  # noqa: PLC0415
                    feature_excel_path = str(Path(DEFAULT_OUTPUT_EXCEL_PATH).parent / "feature_list.xlsx")
                    export_feature_list_excel(feature_tree, feature_excel_path)
                    logger.info(
                        "[동적 발견] 라운드 %d → 신규 기능 %d개, TC %d건 (기능리스트 저장 완료)",
                        round_num + 1, len(new_features), len(new_feature_tcs),
                    )

                # FAIL 후 AI가 제안한 추가 TC
                if additional_tcs:
                    current_batch.extend(additional_tcs)
                    ctx.test_cases.extend(additional_tcs)
                    logger.info(
                        "[추가TC] 라운드 %d → FAIL 분석 추가 TC %d건 다음 라운드에 실행",
                        round_num + 1, len(additional_tcs),
                    )

            ctx.test_results = all_results
            # ── 동적 발견 루프 끝 ─────────────────────────────────────────

            ctx.stage = WorkflowStage.REPORTING
            ctx.excel_output_path = await self._stage_5_reporting(
                ctx.test_cases, ctx.test_results, output_excel_path
            )

            ctx.stage = WorkflowStage.HIR_BATCH_LEARNING
            ctx.blocked_tasks = await self._stage_6_hir_batch_learning(
                target_url, ctx.test_results, on_remote_control_needed
            )

            ctx.stage = WorkflowStage.COMPLETED
            logger.info("AutoQA-Tree 테스트 단계 완료: %s", target_url)

        except Exception:
            ctx.stage = WorkflowStage.FAILED
            logger.exception("테스트 단계 실행 중 오류 발생")
            raise

        return ctx

    # ── 1단계: 메뉴 트리 탐색 ───────────────────────────────────────

    async def _stage_1_tree_exploration(self, target_url: str) -> FeatureTree:
        logger.info("[1단계] 메뉴 트리 탐색 시작: %s", target_url)
        tree = await self.tree_explorer.explore(target_url)
        logger.info(
            "[1단계] 완료: 대분류 %d개 추출", len(tree.root_nodes)
        )
        return tree

    # ── ★ 인간 검수 게이트웨이 ──────────────────────────────────────

    async def _stage_2_human_review(
        self, tree: FeatureTree, on_feature_list_review: FeatureListReviewCallback
    ) -> FeatureTree:
        logger.info("[인간 검수] 기능 리스트를 질문자에게 제시하고 응답 대기")
        # UI 레이어가 화면을 멈춰 사용자에게 보여주고, 삭제/수정 + [확인/다음]까지 처리한 뒤
        # confirm_and_proceed()가 호출된 FeatureTree를 돌려줘야 한다.
        reviewed_tree = await on_feature_list_review(tree)
        self.tree_explorer.ensure_reviewed(reviewed_tree)
        logger.info("[인간 검수] 완료 - 다음 단계로 진입")
        return reviewed_tree

    # ── 2단계: 동적 필터링 & TC 생성 ────────────────────────────────

    async def _stage_3_tc_generation(self, tree: FeatureTree):
        logger.info("[2단계] TC 생성 시작")
        test_cases = await self.tc_generator.generate_for_tree(tree)
        logger.info("[2단계] 완료: TC %d건 생성 (네거티브 케이스 %d건 포함)",
                     len(test_cases), sum(1 for tc in test_cases if tc.is_negative_case))
        return test_cases

    async def _stage_3_tc_generation_for_features(self, features: list[FeatureNode]):
        """동적 발견 기능에 대해서만 TC를 생성하는 헬퍼."""
        test_cases = await self.tc_generator.generate_for_features(features)
        logger.info("[TC 생성] 신규 기능 %d개 → TC %d건", len(features), len(test_cases))
        return test_cases

    # ── 3단계: 크로스 세션 실행 ─────────────────────────────────────

    async def _stage_4_cross_session_execution(
        self,
        target_url: str,
        test_cases,
        sessions: list[SessionContext] | None = None,
        known_feature_names: set[str] | None = None,
    ) -> tuple[list[TestResult], list[FeatureNode], list[TestCase]]:
        logger.info("[3단계] 크로스 세션 실행 시작: TC %d건", len(test_cases))
        results, new_features, additional_tcs = await self.cross_session_runner.run_with_discovery(
            target_url, test_cases, sessions=sessions, known_feature_names=known_feature_names
        )
        pass_cnt = sum(1 for r in results if r.status.value == "P")
        fail_cnt = sum(1 for r in results if r.status.value == "F")
        blocked_cnt = sum(1 for r in results if r.status.value == "BLOCKED")
        logger.info("[3단계] 완료: P=%d, F=%d, BLOCKED=%d, 추가TC제안=%d", pass_cnt, fail_cnt, blocked_cnt, len(additional_tcs))
        return results, new_features, additional_tcs

    # ── 4단계: 결과 리포팅 ──────────────────────────────────────────

    async def _stage_5_reporting(
        self, test_cases, results: list[TestResult], output_path: str
    ) -> str:
        logger.info("[4단계] 엑셀 리포트 생성 시작")
        path = self.excel_reporter.build_with_tc_sheet(test_cases, results, output_path)
        logger.info("[4단계] 완료: %s", path)
        return path

    # ── 5단계: 배치형 원격 제어 & URL 귀속 학습 ──────────────────────

    async def _stage_6_hir_batch_learning(
        self,
        target_url: str,
        results: list[TestResult],
        on_remote_control_needed: RemoteControlCallback,
    ) -> list[BlockedTask]:
        logger.info("[5단계] 보류 과제 수집 시작")
        blocked_tasks = self.hir_agent.collect_blocked_tasks(target_url, results)

        if not blocked_tasks:
            logger.info("[5단계] 보류 과제 없음 - HIR 단계 스킵")
            return []

        logger.info("[5단계] 보류 과제 %d건 발견 - 배치 원격 제어 시작", len(blocked_tasks))
        await self.hir_agent.resolve_batch(blocked_tasks, on_remote_control_needed)
        logger.info("[5단계] 완료: 학습된 경로 %d건", len(blocked_tasks))
        return blocked_tasks
