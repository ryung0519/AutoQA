"""Persist the optional first click per target URL, without credentials."""
import json
from dataclasses import asdict
from pathlib import Path

from autoqa.config_loader import ExplorationStart, PROJECT_ROOT

STORE_PATH = PROJECT_ROOT / ".exploration_starts.json"


def _read(path):
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("첫 동작 저장 파일의 형식이 잘못되었습니다.")
    return data


def load_first_action(url, path=None):
    data = _read(Path(path) if path else STORE_PATH).get(url)
    if not data:
        return None
    if (not isinstance(data, dict) or data.get("mode") != "click"
            or not isinstance(data.get("target"), str)
            or not isinstance(data.get("selector", ""), str)
            or not (data["target"] or data.get("selector"))):
        raise ValueError("저장된 첫 동작이 잘못되었습니다. --reset-first-action으로 초기화하세요.")
    return ExplorationStart("click", data["target"], data.get("selector", ""))


def save_first_action(url, action, path=None):
    path = Path(path) if path else STORE_PATH
    data = _read(path)
    data[url] = asdict(action)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def clear_first_action(url, path=None):
    path = Path(path) if path else STORE_PATH
    data = _read(path)
    if url in data:
        del data[url]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
