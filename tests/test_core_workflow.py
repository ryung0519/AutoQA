"""
AutoQA-Tree 핵심 모듈 단위 테스트

브라우저(Playwright)가 필요한 cross_session_runner는 별도 통합 테스트로 분리하고,
여기서는 네트워크/브라우저 없이 검증 가능한 골격 로직을 집중적으로 테스트한다:
    - FeatureTree 삭제/평탄화
    - ★ 인간 검수 게이트 (검수 안 하면 다음 단계 진입 차단)
    - URL 귀속형 휘발성 학습 메모리 (5단계 핵심 규칙)
    - TC 포맷 가이드라인 (어미 규칙) 검증
    - 엑셀 리포터 (F일 때만 상세 요약 기록)
"""

from __future__ import annotations

import asyncio
import os
import tempfile

import pytest

from autoqa.core.models import (
    FeatureCategoryLevel,
    FeatureNode,
    FeatureTree,
    TestCase,
    TestResult,
    TestResultStatus,
)
from autoqa.modules.excel_reporter import ExcelReporter
from autoqa.modules.tc_generator import TCFormatError, TCGenerator
from autoqa.modules.tree_explorer import HumanReviewRequiredError, TreeExplorer
from autoqa.storage.memory_store import UrlBoundMemoryStore
from autoqa.utils.ai_client import MockAIClient


# ──────────────────────────────────────────────────────────────────────
# 1단계: 기능 트리 / 인간 검수 게이트
# ──────────────────────────────────────────────────────────────────────

def test_feature_node_deletion_excludes_subtree_from_flatten():
    root = FeatureNode(name="대분류", level=FeatureCategoryLevel.MAJOR)
    child_keep = FeatureNode(name="유지", level=FeatureCategoryLevel.MINOR)
    child_delete = FeatureNode(name="삭제대상", level=FeatureCategoryLevel.MINOR)
    root.children = [child_keep, child_delete]

    child_delete.mark_deleted()
    flat = root.flatten()

    names = [n.name for n in flat]
    assert "삭제대상" not in names
    assert "유지" in names


def test_feature_node_rename_keeps_original_name():
    node = FeatureNode(name="로그인페이지")
    node.rename("아이디/비밀번호 로그인")
    assert node.name == "아이디/비밀번호 로그인"
    assert node.original_name == "로그인페이지"
    assert node.is_human_edited is True


def test_ensure_reviewed_blocks_unreviewed_tree():
    explorer = TreeExplorer(ai_client=MockAIClient())
    tree = FeatureTree(target_url="https://example.com", is_reviewed_by_human=False)
    with pytest.raises(HumanReviewRequiredError):
        explorer.ensure_reviewed(tree)


def test_ensure_reviewed_passes_after_confirmation():
    explorer = TreeExplorer(ai_client=MockAIClient())
    tree = FeatureTree(target_url="https://example.com", is_reviewed_by_human=False)
    explorer.confirm_and_proceed(tree)
    explorer.ensure_reviewed(tree)  # 예외 없이 통과해야 함


def test_apply_human_edits_deletion_and_rename():
    explorer = TreeExplorer(ai_client=MockAIClient())
    node = FeatureNode(name="원래이름")
    tree = FeatureTree(target_url="https://example.com", root_nodes=[node])

    explorer.apply_human_edits(tree, renames={node.id: "새이름"})
    assert node.name == "새이름"
    assert node.is_human_edited is True

    explorer.apply_human_edits(tree, deletions=[node.id])
    assert node.is_deleted is True


# ──────────────────────────────────────────────────────────────────────
# 5단계: URL 귀속형 휘발성 학습 메모리 (핵심 규칙)
# ──────────────────────────────────────────────────────────────────────

def test_memory_keeps_when_url_matches():
    store = UrlBoundMemoryStore()
    store.remember("https://site-a.com", ["메인", "설정", "저장"])

    recalled = store.recall("https://site-a.com")
    assert recalled == ["메인", "설정", "저장"]


def test_memory_resets_when_url_changes():
    store = UrlBoundMemoryStore()
    store.remember("https://site-a.com", ["메인", "설정", "저장"])

    # 다른 URL로 테스트 대상이 바뀌면 그 URL에 대한 기억이 없어야 함
    recalled = store.recall("https://site-b.com")
    assert recalled is None


def test_reset_all_except_clears_stale_urls():
    store = UrlBoundMemoryStore()
    store.remember("https://old-site.com", ["A", "B"])
    store.remember("https://another-old.com", ["C"])

    reset_count = store.reset_all_except("https://new-site.com")

    assert reset_count == 2
    assert store.has_memory_for("https://old-site.com") is False
    assert store.has_memory_for("https://another-old.com") is False


def test_memory_persists_to_disk_and_reloads():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "mem.json")
        store1 = UrlBoundMemoryStore(persist_path=path)
        store1.remember("https://site-a.com", ["메인", "확인"])

        store2 = UrlBoundMemoryStore(persist_path=path)  # 디스크에서 재로딩
        recalled = store2.recall("https://site-a.com")
        assert recalled == ["메인", "확인"]


# ──────────────────────────────────────────────────────────────────────
# 2단계: TC 생성 / 포맷 가이드라인
# ──────────────────────────────────────────────────────────────────────

def test_tc_format_validation_rejects_wrong_scenario_suffix():
    bad_tc = TestCase(
        tc_id="TC_001",
        major="A", middle="B", minor="C",
        scenario="잘못된 시나리오 문장",  # "~지 확인"으로 안 끝남
        input_data="x",
        expected_output="성공 처리됨을 확인함",
    )
    with pytest.raises(TCFormatError):
        TCGenerator._validate_format(bad_tc)


def test_tc_format_validation_rejects_wrong_expected_suffix():
    bad_tc = TestCase(
        tc_id="TC_002",
        major="A", middle="B", minor="C",
        scenario="정상 동작하는지 확인",
        input_data="x",
        expected_output="성공 처리됨",  # "됨을 확인함"으로 안 끝남
    )
    with pytest.raises(TCFormatError):
        TCGenerator._validate_format(bad_tc)


def test_tc_format_validation_accepts_correct_suffixes():
    good_tc = TestCase(
        tc_id="TC_003",
        major="A", middle="B", minor="C",
        scenario="정상 동작하는지 확인",
        input_data="x",
        expected_output="성공 처리됨을 확인함",
    )
    TCGenerator._validate_format(good_tc)  # 예외 없이 통과


def test_generate_for_tree_injects_negative_cases_for_login_feature():
    async def _run():
        generator = TCGenerator(ai_client=MockAIClient())
        login_node = FeatureNode(name="로그인", level=FeatureCategoryLevel.MINOR, url="https://x.com/login")
        tree = FeatureTree(target_url="https://x.com", root_nodes=[login_node])

        cases = await generator.generate_for_tree(tree)
        negative_cases = [c for c in cases if c.is_negative_case]
        assert len(negative_cases) >= 2  # SQLi + XSS
        assert any("SQL Injection" in c.scenario for c in negative_cases)
        assert any("XSS" in c.scenario for c in negative_cases)

    asyncio.run(_run())


def test_generate_for_tree_skips_deleted_features():
    async def _run():
        generator = TCGenerator(ai_client=MockAIClient())
        node = FeatureNode(name="삭제된기능", level=FeatureCategoryLevel.MINOR)
        node.mark_deleted()
        tree = FeatureTree(target_url="https://x.com", root_nodes=[node])

        cases = await generator.generate_for_tree(tree)
        assert cases == []

    asyncio.run(_run())


def test_generate_for_tree_only_targets_leaf_nodes():
    """대분류/중분류처럼 자식을 가진 중간 노드는 TC 생성 대상에서 제외되어야 한다"""
    async def _run():
        generator = TCGenerator(ai_client=MockAIClient())
        major = FeatureNode(name="회원관리", level=FeatureCategoryLevel.MAJOR)
        middle = FeatureNode(name="로그인", level=FeatureCategoryLevel.MIDDLE)
        minor = FeatureNode(name="아이디/비밀번호 로그인", level=FeatureCategoryLevel.MINOR)
        middle.children = [minor]
        major.children = [middle]
        tree = FeatureTree(target_url="https://x.com", root_nodes=[major])

        cases = await generator.generate_for_tree(tree)
        # leaf인 "아이디/비밀번호 로그인"에서만 TC가 나와야 하고, 중간 노드 이름은 나오면 안 됨
        assert all(c.minor == "아이디/비밀번호 로그인" for c in cases)
        assert not any(c.minor == "로그인" for c in cases)
        assert not any(c.minor == "회원관리" for c in cases)

    asyncio.run(_run())


def test_generated_tc_uses_concrete_fixture_input_not_placeholder():
    """입력값이 '정상 입력' 같은 placeholder가 아니라 fixture의 구체값이어야 한다"""
    async def _run():
        generator = TCGenerator(ai_client=MockAIClient())
        login_node = FeatureNode(name="아이디/비밀번호 로그인", level=FeatureCategoryLevel.MINOR, url="https://x.com/login")
        tree = FeatureTree(target_url="https://x.com", root_nodes=[login_node])

        cases = await generator.generate_for_tree(tree)
        normal_case = next(c for c in cases if c.case_key == "normal")

        assert normal_case.input_data != "정상 입력"
        assert "testuser01" in normal_case.input_data
        assert "Passw0rd!23" in normal_case.input_data

    asyncio.run(_run())


# ──────────────────────────────────────────────────────────────────────
# 재현 경로: fixture 기반 UI 액션 시퀀스 (번호 매김, 클릭/입력 1:1 대응)
# ──────────────────────────────────────────────────────────────────────

def test_scenario_fixture_renders_numbered_ui_steps_with_concrete_values():
    from autoqa.fixtures.scenario_fixtures import get_fixture

    fixture = get_fixture("프로필 이미지 업로드", "normal")
    path = fixture.reproduction_path()

    assert path[0] == "1.앱 접속"
    assert any("profile_photo.jpg" in step for step in path)
    # 번호가 1부터 순서대로 매겨져야 한다
    numbers = [int(step.split(".", 1)[0]) for step in path]
    assert numbers == list(range(1, len(path) + 1))


def test_login_and_upload_fixtures_have_distinct_concrete_paths():
    from autoqa.fixtures.scenario_fixtures import get_fixture

    login_path = get_fixture("아이디/비밀번호 로그인", "normal").reproduction_path()
    upload_path = get_fixture("프로필 이미지 업로드", "normal").reproduction_path()

    assert any("testuser01" in s for s in login_path)
    assert any("profile_photo.jpg" in s for s in upload_path)
    assert login_path != upload_path


# ──────────────────────────────────────────────────────────────────────
# 4단계: 엑셀 리포터 (F일 때만 상세 요약 기록)
# ──────────────────────────────────────────────────────────────────────

def test_excel_reporter_only_fills_detail_for_fail():
    pass_tc = TestCase(
        tc_id="TC_P", major="A", middle="B", minor="C",
        scenario="정상 동작하는지 확인", input_data="x", expected_output="성공됨을 확인함",
    )
    fail_tc = TestCase(
        tc_id="TC_F", major="A", middle="B", minor="C",
        scenario="비정상 동작 여부 확인하는지 확인", input_data="y", expected_output="실패 처리됨을 확인함",
    )

    pass_result = TestResult(tc=pass_tc, status=TestResultStatus.PASS)
    fail_result = TestResult(
        tc=fail_tc, status=TestResultStatus.FAIL,
        detail_summary="버튼 클릭 후 응답 없음",
        reproduction_path=["메인 진입", "버튼 클릭"],
    )

    assert pass_result.needs_detail_summary() is False
    assert fail_result.needs_detail_summary() is True

    with tempfile.TemporaryDirectory() as tmp:
        output_path = os.path.join(tmp, "report.xlsx")
        reporter = ExcelReporter()
        reporter.build([pass_result, fail_result], output_path)
        assert os.path.exists(output_path)

        from openpyxl import load_workbook
        wb = load_workbook(output_path)
        ws = wb.active
        # 헤더 다음 행(2)=PASS, 3=FAIL. 컬럼 9 = 상세 테스트 결과
        # openpyxl은 빈 문자열("")을 셀에 쓰면 None으로 저장하므로 둘 다 "공란"으로 취급한다
        assert ws.cell(row=2, column=9).value in (None, "")  # PASS는 공란
        assert ws.cell(row=3, column=9).value == "버튼 클릭 후 응답 없음"  # FAIL은 채워짐
        assert ws.cell(row=3, column=10).value == "메인 진입 → 버튼 클릭"


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
