"""
config.yaml 로더

URL, AI 프로바이더, API 키, 모델 등을 config.yaml 한 곳에서만 관리하기 위한 모듈.
main.py는 이 모듈을 통해서만 설정값을 읽으므로, config.yaml의 값만 바꾸면
명령줄 인자를 따로 주지 않아도 전체 시스템에 그대로 적용된다.

우선순위: 명령줄 인자(CLI) > config.yaml > 코드 기본값
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from autoqa.paths import WORKSPACE

PROJECT_ROOT = WORKSPACE
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"

# 사용자 환경(Windows/Mac/Linux)에 관계없이 동작하도록, 기본 출력 경로는
# 항상 "이 프로젝트 폴더 기준 상대 경로"로 둔다. 절대경로(/mnt/... 또는
# /home/... 같은 리눅스 전용 경로)를 기본값으로 박아두면 다른 OS에서
# "디렉터리 이름 구문이 잘못되었습니다" 같은 에러가 난다.
DEFAULT_OUTPUT_EXCEL_PATH = str(PROJECT_ROOT / "outputs" / "autoqa_report.xlsx")
DEFAULT_LEARNED_PATHS_PATH = str(PROJECT_ROOT / ".learned_paths.json")


@dataclass
class AccountCredentials:
    """타겟 사이트 로그인 계정 1개 (username이 비어 있으면 '미설정'으로 간주)"""
    username: str = ""
    password: str = ""

    def is_set(self) -> bool:
        return bool(self.username)


@dataclass
class ExplorationStart:
    """Optional first action before stage-one exploration."""
    mode: str = "none"  # none | click | manual
    target: str = ""
    selector: str = ""  # Recorded from the first manual click; not user-entered JS.


@dataclass
class AppConfig:
    target_url: str = "https://example.com"
    provider: str = "mock"
    api_key: str | None = None
    model: str | None = None
    show_browser: bool = False
    output_excel_path: str = DEFAULT_OUTPUT_EXCEL_PATH
    learned_paths_path: str = DEFAULT_LEARNED_PATHS_PATH
    reference_docs: list[str] = field(default_factory=list)
    user_account: AccountCredentials = field(default_factory=AccountCredentials)
    admin_account: AccountCredentials = field(default_factory=AccountCredentials)
    exploration_start: ExplorationStart = field(default_factory=ExplorationStart)


class ConfigParseError(Exception):
    """config.yaml 파싱에 실패했을 때, 어디가 문제인지 사용자에게 명확히 알려주기 위한 예외"""


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """
    config.yaml을 읽어 AppConfig로 변환한다.
    파일이 없으면 코드 기본값(AppConfig())을 그대로 반환한다 (에러 없이 동작).
    파일은 있지만 YAML 문법이 깨졌으면, 어디가 문제인지 알려주는 ConfigParseError를 낸다.
    """
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    if not path.exists():
        return AppConfig()

    with open(path, "r", encoding="utf-8") as f:
        raw_text = f.read()

    try:
        raw = yaml.safe_load(raw_text) or {}
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        location = f" ({mark.line + 1}번째 줄 근처)" if mark else ""
        raise ConfigParseError(
            f"config.yaml 파일의 문법이 잘못되었습니다{location}.\n"
            f"흔한 원인: 따옴표로 감싼 문자열 안에 백슬래시(\\)가 들어간 경우입니다.\n"
            f"경로를 적을 때는 백슬래시 대신 슬래시(/)를 사용하세요. 예: \"C:/Users/me/report.xlsx\"\n"
            f"원본 오류: {exc}"
        ) from exc

    accounts_raw = raw.get("accounts") or {}
    user_raw = accounts_raw.get("user") or {}
    admin_raw = accounts_raw.get("admin") or {}

    ref_docs_raw = raw.get("reference_docs") or []
    reference_docs = [str(p) for p in ref_docs_raw if p] if isinstance(ref_docs_raw, list) else []

    start_raw = raw.get("exploration_start") or {}
    if not isinstance(start_raw, dict):
        raise ConfigParseError("exploration_start는 mode와 target을 가진 설정이어야 합니다.")
    mode = start_raw.get("mode", "none")
    target = start_raw.get("target", "")
    if not isinstance(mode, str) or mode not in {"none", "click", "manual"}:
        raise ConfigParseError("exploration_start.mode는 none, click, manual 중 하나여야 합니다.")
    if not isinstance(target, str) or (mode == "click" and not target.strip()):
        raise ConfigParseError("click 모드에는 exploration_start.target에 메뉴/버튼 이름을 입력하세요.")

    return AppConfig(
        exploration_start=ExplorationStart(mode=mode, target=target.strip()),
        target_url=raw.get("target_url") or AppConfig.target_url,
        provider=raw.get("provider") or AppConfig.provider,
        api_key=raw.get("api_key") or None,
        model=raw.get("model") or None,
        show_browser=bool(raw.get("show_browser", False)),
        output_excel_path=raw.get("output_excel_path") or DEFAULT_OUTPUT_EXCEL_PATH,
        learned_paths_path=raw.get("learned_paths_path") or DEFAULT_LEARNED_PATHS_PATH,
        reference_docs=reference_docs,
        user_account=AccountCredentials(
            username=user_raw.get("username") or "", password=user_raw.get("password") or ""
        ),
        admin_account=AccountCredentials(
            username=admin_raw.get("username") or "", password=admin_raw.get("password") or ""
        ),
    )


def apply_cli_overrides(config: AppConfig, **overrides) -> AppConfig:
    """
    명령줄 인자로 들어온 값이 있으면(None이 아니면) config.yaml 값을 덮어쓴다.
    명령줄 인자를 안 주면 config.yaml 값이 그대로 유지된다.
    """
    for key, value in overrides.items():
        if value is not None and hasattr(config, key):
            setattr(config, key, value)
    return config


def build_sessions(config: AppConfig) -> list:
    """
    config.yaml의 accounts 설정을 CrossSessionRunner가 쓰는 SessionContext 리스트로 변환한다.

    - user.username이 비어 있으면 계정이 전혀 설정되지 않은 것으로 보고,
      CrossSessionRunner의 기본 동작(비로그인 2세션)에 맡기기 위해 None을 반환한다.
    - user만 설정되어 있으면 user 세션 1개만 만든다 (관리자/일반 권한 차이가 없는 사이트).
    - admin까지 설정되어 있으면 admin/user 세션 2개를 모두 만든다.
    """
    from autoqa.core.models import SessionContext  # 순환 import 방지를 위해 지연 임포트

    if not config.user_account.is_set():
        return None

    sessions = [
        SessionContext(
            name="user",
            role_description="일반 유저 창",
            username=config.user_account.username,
            password=config.user_account.password,
        )
    ]
    if config.admin_account.is_set():
        sessions.insert(
            0,
            SessionContext(
                name="admin",
                role_description="관리자 창",
                username=config.admin_account.username,
                password=config.admin_account.password,
            ),
        )
    return sessions
