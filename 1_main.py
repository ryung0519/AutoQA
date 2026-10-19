"""
1단계: 메뉴 트리 탐색 + 인간 검수

config.yaml의 target_url을 크롤링해 기능 리스트 초안을 만들고,
Excel에서 사람이 직접 검수(삭제/이름수정)한다.
검수 결과는 feature_trees/<URL>.json에 저장된다.

TC 생성 및 실행은 2_main.py에서 수행한다.

실행:
    python 1_main.py
    python 1_main.py --url https://other-site.com
"""

from __future__ import annotations

import argparse
import asyncio

from autoqa.ai_providers.factory import create_ai_client
from autoqa.config_loader import apply_cli_overrides, build_sessions, load_config
from autoqa.utils.exploration_start import choose_exploration_start
from autoqa.utils.doc_reader import build_reference_content, scan_directory, scan_document_entries
from autoqa.core.models import FeatureTree
from autoqa.core.orchestrator import AutoQATreeOrchestrator
from autoqa.modules.excel_reporter import export_feature_list_excel, import_feature_list_excel
from autoqa.storage.feature_tree_store import save_feature_tree
from autoqa.utils.logger import get_logger

logger = get_logger(__name__)


async def excel_feature_list_review(tree: FeatureTree) -> FeatureTree:
    """기능 리스트 초안을 Excel로 저장하고, 편집 완료 후 수정된 내용을 읽어 반환한다."""
    from pathlib import Path
    from autoqa.config_loader import DEFAULT_OUTPUT_EXCEL_PATH

    feature_excel_path = str(Path(DEFAULT_OUTPUT_EXCEL_PATH).parent / "feature_list.xlsx")
    excel_path = export_feature_list_excel(tree, feature_excel_path)

    print("\n" + "=" * 70)
    print(f"기능리스트 초안이 Excel로 저장되었습니다:")
    print(f"  {excel_path}")
    print()
    print("Excel 파일을 열어서 검토하세요:")
    print("  - 불필요한 기능 행 삭제")
    print("  - 기능명 수정 (해당 셀 직접 편집)")
    print("  - 행 추가 시 같은 컬럼 구조 유지")
    print()
    print("편집 완료 후 Excel을 저장(Ctrl+S)하세요.")
    print("=" * 70)

    await asyncio.to_thread(input, "\nExcel 편집 완료 후 Enter를 누르세요: ")

    print("\n[읽기] 수정된 Excel을 불러오는 중...")
    reviewed_tree = import_feature_list_excel(excel_path, tree.target_url)

    leaf_count = len(list(reviewed_tree.all_active_leaf_features()))
    print(f"[완료] 기능 {leaf_count}개 확인됨\n")
    return reviewed_tree


def parse_cli_overrides() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="1단계: 메뉴 트리 탐색 + 인간 검수 (기본 설정은 config.yaml 참조)"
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
    start_group = parser.add_mutually_exclusive_group()
    start_group.add_argument("--first-click", help="로그인 후 한 번 클릭할 메뉴/버튼의 정확한 이름")
    start_group.add_argument("--manual-start", action="store_true", help="저장된 첫 동작이 없으면 직접 한 번 클릭해 기록")
    start_group.add_argument("--skip-first-action", action="store_true", help="설정된 첫 동작을 이번 실행에서 생략")
    parser.add_argument("--reset-first-action", action="store_true", help="현재 사이트의 첫 동작을 초기화하고 다시 선택")
    args = parser.parse_args()
    if args.first_click is not None and not args.first_click.strip():
        parser.error("--first-click에는 메뉴/버튼 이름이 필요합니다.")
    return args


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

    config.exploration_start = await choose_exploration_start(
        config.target_url, config.exploration_start,
        first_click=args.first_click, manual=args.manual_start,
        skip=args.skip_first_action, reset=args.reset_first_action,
    )

    logger.info("설정: target_url=%s, provider=%s", config.target_url, config.provider)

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

    sessions = build_sessions(config)
    if sessions:
        logger.info("탐색 로그인 계정: %s", sessions[0].username)
    else:
        logger.info("계정 정보 미설정 - 비로그인 상태로 탐색")

    orchestrator = AutoQATreeOrchestrator(
        ai_client=ai_client,
        headless_browser=not config.show_browser,
        sessions=sessions,
        exploration_start=config.exploration_start,
    )

    tree = await orchestrator.run_exploration_phase(
        target_url=config.target_url,
        on_feature_list_review=excel_feature_list_review,
    )

    saved_path = save_feature_tree(tree)

    # 기능 리스트를 Excel로도 저장
    from pathlib import Path
    from autoqa.config_loader import DEFAULT_OUTPUT_EXCEL_PATH
    feature_excel_path = str(Path(DEFAULT_OUTPUT_EXCEL_PATH).parent / "feature_list.xlsx")
    excel_path = export_feature_list_excel(tree, feature_excel_path)

    print("\n" + "=" * 70)
    print(f"검수 완료! 최종 기능 리스트가 저장되었습니다:")
    print(f"  JSON : {saved_path}")
    print(f"  Excel: {excel_path}")
    print(f"\n이제 다음 명령으로 테스트를 실행하세요:")
    print(f"  python 2_main.py")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
