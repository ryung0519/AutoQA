"""
2~5단계: TC 생성 -> 크로스 세션 실행 -> 결과 리포팅 -> HIR

1_main.py에서 저장해둔 기능 리스트(feature_trees/<URL>.json)를 불러와
이어서 진행한다:
    2단계: TC 생성
    3단계: 크로스 세션 실행 (실제 클릭/입력, 자동 로그인 포함)
    4단계: 결과 리포팅 (엑셀)
    5단계: 배치형 원격 제어 & URL 귀속 학습 (HIR)

실행:
    python 2_main.py
    python 2_main.py --url https://other-site.com
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json

from pathlib import Path

from autoqa.ai_providers.factory import create_ai_client
from autoqa.config_loader import DEFAULT_OUTPUT_EXCEL_PATH, apply_cli_overrides, build_sessions, load_config
from autoqa.utils.doc_reader import build_reference_content, scan_directory, scan_document_entries
from autoqa.core.models import BlockedTask, TestCase
from autoqa.core.orchestrator import AutoQATreeOrchestrator
from autoqa.modules.excel_reporter import import_feature_list_excel
from autoqa.modules.tree_explorer import HumanReviewRequiredError
from autoqa.storage.feature_tree_store import FeatureTreeNotFoundError, load_feature_tree
from autoqa.storage.memory_store import UrlBoundMemoryStore
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)


async def console_remote_control(task: BlockedTask) -> list[str]:
    """
    5단계 원격 제어 팝업 시뮬레이션.
    실제로는 막힌 화면을 띄워 질문자가 직접 클릭한 경로를 캡처한다.
    데모에서는 고정된 예시 경로를 학습시킨다.
    """
    print(f"\n[원격 제어 필요] TC={task.test_result.tc.tc_id} 사유={task.blocked_reason}")
    print("[데모 모드] 질문자가 다음 경로를 직접 클릭했다고 가정합니다: 메인 > 팝업 닫기 > 재시도")
    return ["메인 화면 진입", "팝업 닫기 버튼 클릭", "원래 시나리오 재시도"]


def parse_cli_overrides() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="2~5단계: TC 생성/실행/리포팅/HIR (기본 설정은 config.yaml 참조)"
    )
    parser.add_argument("--url", dest="target_url", default=None, help="config.yaml의 target_url을 덮어씀")
    parser.add_argument(
        "--provider", default=None, choices=["mock", "claude", "gpt", "openai", "gemini"],
        help="config.yaml의 provider를 덮어씀",
    )
    parser.add_argument("--api-key", dest="api_key", default=None, help="config.yaml의 api_key를 덮어씀")
    parser.add_argument("--model", default=None, help="config.yaml의 model을 덮어씀")
    parser.add_argument(
        "--config", dest="config_path", default=None, help="config.yaml 경로 직접 지정 (기본: 프로젝트 루트)"
    )
    parser.add_argument(
        "--show-browser", dest="show_browser", action="store_const", const=True, default=None,
        help="브라우저 창을 화면에 띄워서 실행 (config.yaml의 show_browser를 덮어씀)",
    )
    parser.add_argument(
        "--reuse-tc", dest="reuse_tc", action="store_true", default=False,
        help="TC 생성을 건너뛰고 outputs/test_cases.json의 기존 TC를 그대로 사용",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_cli_overrides()
    config = load_config(args.config_path)
    config = apply_cli_overrides(
        config,
        target_url=args.target_url,
        provider=args.provider,
        api_key=args.api_key,
        model=args.model,
        show_browser=args.show_browser,
    )

    logger.info("설정: target_url=%s, provider=%s", config.target_url, config.provider)

    # 기능리스트 로드: outputs/feature_list.xlsx 있으면 Excel 우선, 없으면 JSON 폴백
    feature_excel_path = Path(DEFAULT_OUTPUT_EXCEL_PATH).parent / "feature_list.xlsx"
    if feature_excel_path.exists():
        logger.info("기능리스트 Excel 발견 -> Excel 기반으로 실행합니다: %s", feature_excel_path)
        feature_tree = import_feature_list_excel(str(feature_excel_path), config.target_url)
        leaf_count = len(list(feature_tree.all_active_leaf_features()))
        logger.info("Excel 로드 완료: leaf 기능 %d개 (TC 생성 대상)", leaf_count)
    else:
        try:
            feature_tree = load_feature_tree(config.target_url)
            logger.info("JSON 기능리스트 로드 완료: %s", config.target_url)
        except FeatureTreeNotFoundError as exc:
            print("\n" + "=" * 70)
            print(str(exc))
            print("또는 outputs/feature_list.xlsx 파일을 준비해도 됩니다.")
            print("=" * 70)
            return

    sessions = build_sessions(config)
    if sessions:
        logger.info("계정 정보 설정됨: %s", ", ".join(s.name for s in sessions))
    else:
        logger.info("계정 정보 미설정 - 비로그인 상태로 진행")

    doc_entries = scan_document_entries("input/document")
    priority_name: str | None = None
    if doc_entries:
        print("\n[참고 문서 목록]")
        for i, entry in enumerate(doc_entries, 1):
            print(f"  {i}. {entry.name}  ({entry.char_count:,}자)")
        raw = await asyncio.to_thread(
            input, "가중치를 높일 문서 번호를 선택하세요 (없으면 Enter — 동일 가중치): "
        )
        raw = raw.strip()
        if raw.isdigit():
            idx = int(raw) - 1
            if 0 <= idx < len(doc_entries):
                priority_name = doc_entries[idx].name
                logger.info("우선 참고 문서 선택: %s", priority_name)
            else:
                print("  ! 범위를 벗어난 번호 — 동일 가중치로 진행합니다.")
        elif raw:
            print("  ! 숫자가 아닌 입력 — 동일 가중치로 진행합니다.")

    reference_content = build_reference_content(doc_entries, priority_name)
    form_content = scan_directory("input/form")
    if reference_content:
        logger.info("참고 문서 로드 완료 (input/document): %d자", len(reference_content))
    if form_content:
        logger.info("형식 문서 로드 완료 (input/form): %d자", len(form_content))
    ai_client = create_ai_client(
        provider=config.provider, api_key=config.api_key, model=config.model,
        reference_content=reference_content,
        form_content=form_content,
    )
    logger.info("AI 프로바이더 구현체: %s", type(ai_client).__name__)

    memory_store = UrlBoundMemoryStore(persist_path=config.learned_paths_path)
    orchestrator = AutoQATreeOrchestrator(
        ai_client=ai_client,
        memory_store=memory_store,
        headless_browser=not config.show_browser,
    )

    # --reuse-tc: TC 생성 건너뛰고 저장된 TC 재사용
    initial_test_cases: list[TestCase] | None = None
    tc_save_path = Path(DEFAULT_OUTPUT_EXCEL_PATH).parent / "test_cases.json"
    if args.reuse_tc:
        if not tc_save_path.exists():
            print(f"\n[오류] --reuse-tc 옵션을 사용하려면 먼저 TC를 생성해야 합니다: {tc_save_path}")
            return
        raw_tcs = json.loads(tc_save_path.read_text(encoding="utf-8"))
        initial_test_cases = [TestCase(**item) for item in raw_tcs]
        logger.info("--reuse-tc: 기존 TC %d건 로드 완료 (%s)", len(initial_test_cases), tc_save_path)

    try:
        ctx = await orchestrator.run_test_phase(
            feature_tree=feature_tree,
            on_remote_control_needed=console_remote_control,
            output_excel_path=config.output_excel_path,
            sessions=sessions,
            initial_test_cases=initial_test_cases,
        )
    except HumanReviewRequiredError:
        print("\n" + "=" * 70)
        print("저장된 기능 리스트가 아직 검수를 거치지 않은 상태입니다.")
        print("1_explore.py를 다시 실행해 검수를 완료한 뒤 시도하세요.")
        print("=" * 70)
        return

    print("\n" + "=" * 70)
    print(f"파이프라인 단계: {ctx.stage.value}")
    print(f"생성된 TC 수: {len(ctx.test_cases)}")
    print(f"실행된 결과 수: {len(ctx.test_results)}")
    print(f"보류(HIR 대상) 과제 수: {len(ctx.blocked_tasks)}")
    print(f"엑셀 리포트: {ctx.excel_output_path}")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
