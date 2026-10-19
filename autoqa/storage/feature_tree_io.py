"""
FeatureTree 저장/복원 (1번 스크립트와 2번 스크립트를 잇는 다리)

1_explore.py가 만든 "인간 검수까지 끝난 FeatureTree"를 URL별 JSON 파일로 저장하고,
2_test.py가 그 파일을 읽어 TC 생성부터 이어가게 한다.

파일명은 target_url을 안전한 파일명으로 변환해 만들며, 같은 URL로 다시
1_explore.py를 실행하면 같은 파일을 덮어쓴다 (요청사항: "URL별 파일, 같은 URL이면 덮어씀").
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from autoqa.core.models import FeatureCategoryLevel, FeatureNode, FeatureTree

from autoqa.paths import WORKSPACE

PROJECT_ROOT = WORKSPACE
DEFAULT_FEATURE_TREE_DIR = PROJECT_ROOT / "feature_trees"


def url_to_filename(target_url: str) -> str:
    """
    target_url을 OS에 안전한 파일명으로 변환한다.
    가독성을 위해 도메인+경로를 남기고, URL 전체의 짧은 해시를 덧붙여
    경로만 다르고 호스트가 같은 URL끼리 파일명이 충돌하지 않게 한다.
    예: https://example.com/login -> example.com_login_3f9a21.json
    """
    parsed = urlparse(target_url)
    raw = f"{parsed.netloc}{parsed.path}".strip("/") or parsed.netloc or "site"
    safe = re.sub(r"[^a-zA-Z0-9._-]", "_", raw)
    safe = re.sub(r"_+", "_", safe).strip("_")
    digest = hashlib.sha1(target_url.encode("utf-8")).hexdigest()[:8]
    return f"{safe}_{digest}.json"


def get_feature_tree_path(target_url: str, base_dir: str | Path | None = None) -> Path:
    directory = Path(base_dir) if base_dir else DEFAULT_FEATURE_TREE_DIR
    return directory / url_to_filename(target_url)


def save_feature_tree(tree: FeatureTree, base_dir: str | Path | None = None) -> Path:
    """검수가 끝난 FeatureTree를 target_url 기준 JSON 파일로 저장한다 (같은 URL이면 덮어씀)"""
    path = get_feature_tree_path(tree.target_url, base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)

    data = {
        "target_url": tree.target_url,
        "extracted_at": tree.extracted_at.isoformat(),
        "is_reviewed_by_human": tree.is_reviewed_by_human,
        "root_nodes": [_node_to_dict(node) for node in tree.root_nodes],
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_feature_tree(target_url: str, base_dir: str | Path | None = None) -> FeatureTree:
    """
    target_url에 해당하는 저장된 FeatureTree를 불러온다.
    파일이 없으면 FileNotFoundError를 발생시킨다 (2_test.py가 사용자에게
    "먼저 1_explore.py를 실행하세요"라고 안내할 수 있도록).
    """
    path = get_feature_tree_path(target_url, base_dir)
    if not path.exists():
        raise FileNotFoundError(
            f"'{target_url}'에 대해 저장된 기능 리스트가 없습니다 ({path}). "
            "먼저 1_explore.py를 실행해 기능 리스트를 만들고 검수해주세요."
        )

    data = json.loads(path.read_text(encoding="utf-8"))
    tree = FeatureTree(
        target_url=data["target_url"],
        extracted_at=datetime.fromisoformat(data["extracted_at"]),
        is_reviewed_by_human=data.get("is_reviewed_by_human", False),
        root_nodes=[_node_from_dict(raw) for raw in data.get("root_nodes", [])],
    )
    return tree


def _node_to_dict(node: FeatureNode) -> dict:
    return {
        "id": node.id,
        "name": node.name,
        "level": node.level.value,
        "url": node.url,
        "parent_id": node.parent_id,
        "is_deleted": node.is_deleted,
        "is_human_edited": node.is_human_edited,
        "original_name": node.original_name,
        "children": [_node_to_dict(child) for child in node.children],
    }


def _node_from_dict(data: dict) -> FeatureNode:
    return FeatureNode(
        id=data["id"],
        name=data["name"],
        level=FeatureCategoryLevel(data["level"]),
        url=data.get("url"),
        parent_id=data.get("parent_id"),
        is_deleted=data.get("is_deleted", False),
        is_human_edited=data.get("is_human_edited", False),
        original_name=data.get("original_name"),
        children=[_node_from_dict(child) for child in data.get("children", [])],
    )
