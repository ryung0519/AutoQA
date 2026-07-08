"""
feature_tree_store 단위 테스트

핵심 검증 포인트:
    - FeatureTree를 저장했다가 다시 불러오면 동일한 내용(삭제/수정 포함)이어야 한다
    - 같은 URL로 저장하면 이전 파일을 덮어써야 한다
    - 저장된 적 없는 URL을 로드하면 명확한 에러를 내야 한다
    - URL이 파일명으로 안전하게 변환되어야 한다
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from autoqa.core.models import FeatureCategoryLevel, FeatureNode, FeatureTree
from autoqa.storage.feature_tree_store import (
    FeatureTreeNotFoundError,
    list_saved_urls,
    load_feature_tree,
    save_feature_tree,
    url_to_filename,
)


def _make_sample_tree(url: str) -> FeatureTree:
    major = FeatureNode(name="회원관리", level=FeatureCategoryLevel.MAJOR, url=url)
    middle = FeatureNode(name="로그인", level=FeatureCategoryLevel.MIDDLE, url=url)
    minor = FeatureNode(name="아이디/비밀번호 로그인", level=FeatureCategoryLevel.MINOR, url=url)
    middle.children.append(minor)
    major.children.append(middle)
    return FeatureTree(target_url=url, root_nodes=[major], is_reviewed_by_human=True)


def test_save_and_load_round_trip_preserves_structure():
    url = "https://example.com/test1"
    tree = _make_sample_tree(url)

    with tempfile.TemporaryDirectory() as tmp:
        save_feature_tree(tree, base_dir=tmp)
        loaded = load_feature_tree(url, base_dir=tmp)

        assert loaded.target_url == url
        assert loaded.is_reviewed_by_human is True
        assert loaded.root_nodes[0].name == "회원관리"
        assert loaded.root_nodes[0].children[0].name == "로그인"
        assert loaded.root_nodes[0].children[0].children[0].name == "아이디/비밀번호 로그인"


def test_save_preserves_deletions_and_renames():
    url = "https://example.com/test2"
    tree = _make_sample_tree(url)
    leaf = tree.root_nodes[0].children[0].children[0]
    leaf.rename("새이름")
    tree.root_nodes[0].children[0].mark_deleted()

    with tempfile.TemporaryDirectory() as tmp:
        save_feature_tree(tree, base_dir=tmp)
        loaded = load_feature_tree(url, base_dir=tmp)

        loaded_middle = loaded.root_nodes[0].children[0]
        assert loaded_middle.is_deleted is True
        loaded_leaf = loaded_middle.children[0]
        assert loaded_leaf.name == "새이름"
        assert loaded_leaf.is_human_edited is True
        assert loaded_leaf.original_name == "아이디/비밀번호 로그인"


def test_saving_same_url_overwrites_previous_file():
    url = "https://example.com/test3"

    with tempfile.TemporaryDirectory() as tmp:
        tree_v1 = _make_sample_tree(url)
        save_feature_tree(tree_v1, base_dir=tmp)

        tree_v2 = _make_sample_tree(url)
        tree_v2.root_nodes[0].rename("수정된대분류")
        save_feature_tree(tree_v2, base_dir=tmp)

        loaded = load_feature_tree(url, base_dir=tmp)
        assert loaded.root_nodes[0].name == "수정된대분류"

        # 같은 URL에 대한 파일이 1개만 있어야 한다 (덮어쓰기, 누적 아님)
        json_files = list(Path(tmp).glob("*.json"))
        assert len(json_files) == 1


def test_load_missing_url_raises_friendly_error():
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(FeatureTreeNotFoundError):
            load_feature_tree("https://never-saved.com", base_dir=tmp)


def test_url_to_filename_produces_safe_filename():
    safe = url_to_filename("https://example.com/login?x=1&y=2")
    # 위험한 문자(? & : / 등)가 전부 치환되어야 하고, 빈 문자열이 아니어야 한다
    assert "?" not in safe
    assert "&" not in safe
    assert "/" not in safe
    assert ":" not in safe
    assert len(safe) > 0


def test_list_saved_urls_returns_all_saved_targets():
    with tempfile.TemporaryDirectory() as tmp:
        save_feature_tree(_make_sample_tree("https://site-a.com"), base_dir=tmp)
        save_feature_tree(_make_sample_tree("https://site-b.com"), base_dir=tmp)

        urls = list_saved_urls(base_dir=tmp)
        assert "https://site-a.com" in urls
        assert "https://site-b.com" in urls


def test_list_saved_urls_on_empty_dir_returns_empty_list():
    with tempfile.TemporaryDirectory() as tmp:
        empty_subdir = Path(tmp) / "does_not_exist_yet"
        assert list_saved_urls(base_dir=empty_subdir) == []


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))
