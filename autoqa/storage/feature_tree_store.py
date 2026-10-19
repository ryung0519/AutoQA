"""
FeatureTree(기능 리스트) 직렬화 / URL별 파일 저장소

1_explore.py(탐색+검수)가 결과를 저장하고, 2_run_tests.py(TC생성+실행+리포트)가
그 결과를 읽어 이어간다. 두 스크립트는 서로 다른 시점에 실행될 수 있으므로,
파일을 통해서만 상태를 주고받는다 - 메모리를 공유하지 않는다.

저장 위치: feature_trees/<URL을 안전한 파일명으로 변환한 이름>.json
같은 URL로 1단계를 다시 실행하면 해당 파일을 덮어쓴다 (최신 결과만 유지).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from autoqa.core.models import FeatureCategoryLevel, FeatureNode, FeatureTree

from autoqa.paths import WORKSPACE

DEFAULT_FEATURE_TREES_DIR = WORKSPACE / "feature_trees"


class FeatureTreeNotFoundError(Exception):
    """2단계에서 해당 URL의 저장된 기능 리스트를 찾지 못했을 때 발생"""


def url_to_filename(url: str) -> str:
    """
    URL을 파일명으로 쓸 수 있게 안전한 문자열로 변환한다.
    예: "https://example.com/login" -> "https_example_com_login"
    """
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", url)
    safe = safe.strip("_")
    return safe[:150] or "untitled"


def feature_tree_path(url: str, base_dir: str | Path | None = None) -> Path:
    directory = Path(base_dir) if base_dir else DEFAULT_FEATURE_TREES_DIR
    return directory / f"{url_to_filename(url)}.json"


def save_feature_tree(tree: FeatureTree, base_dir: str | Path | None = None) -> Path:
    """검수가 끝난 FeatureTree를 해당 URL의 파일에 저장한다 (있으면 덮어씀)"""
    path = feature_tree_path(tree.target_url, base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "target_url": tree.target_url,
        "is_reviewed_by_human": tree.is_reviewed_by_human,
        "saved_at": datetime.now().isoformat(),
        "root_nodes": [_node_to_dict(node) for node in tree.root_nodes],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_feature_tree(url: str, base_dir: str | Path | None = None) -> FeatureTree:
    """저장된 파일에서 FeatureTree를 복원한다. 없으면 FeatureTreeNotFoundError."""
    path = feature_tree_path(url, base_dir)
    if not path.exists():
        raise FeatureTreeNotFoundError(
            f"'{url}'에 대해 저장된 기능 리스트가 없습니다. "
            f"먼저 1_explore.py를 실행해 기능 리스트를 만들고 검수를 완료하세요. "
            f"(찾은 경로: {path})"
        )

    raw = json.loads(path.read_text(encoding="utf-8"))
    return FeatureTree(
        target_url=raw["target_url"],
        is_reviewed_by_human=bool(raw.get("is_reviewed_by_human", False)),
        root_nodes=[_node_from_dict(n) for n in raw.get("root_nodes", [])],
    )


def list_saved_urls(base_dir: str | Path | None = None) -> list[str]:
    """저장된 기능 리스트가 있는 URL 목록을 반환한다 (2단계에서 선택지를 보여줄 때 사용 가능)"""
    directory = Path(base_dir) if base_dir else DEFAULT_FEATURE_TREES_DIR
    if not directory.exists():
        return []
    urls = []
    for file in sorted(directory.glob("*.json")):
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
            urls.append(raw["target_url"])
        except (json.JSONDecodeError, KeyError, OSError):
            continue
    return urls


# ── 내부 직렬화 헬퍼 ─────────────────────────────────────────────────

def _node_to_dict(node: FeatureNode) -> dict:
    return {
        "id": node.id,
        "name": node.name,
        "level": node.level.value,
        "url": node.url,
        "parent_id": node.parent_id,
        "description": node.description,
        "precondition": node.precondition,
        "is_deleted": node.is_deleted,
        "is_human_edited": node.is_human_edited,
        "original_name": node.original_name,
        "children": [_node_to_dict(c) for c in node.children],
    }


def _node_from_dict(raw: dict) -> FeatureNode:
    return FeatureNode(
        id=raw["id"],
        name=raw["name"],
        level=FeatureCategoryLevel(raw["level"]),
        url=raw.get("url"),
        parent_id=raw.get("parent_id"),
        description=raw.get("description", ""),
        precondition=raw.get("precondition", ""),
        is_deleted=bool(raw.get("is_deleted", False)),
        is_human_edited=bool(raw.get("is_human_edited", False)),
        original_name=raw.get("original_name"),
        children=[_node_from_dict(c) for c in raw.get("children", [])],
    )
