"""
config.yaml 로더 단위 테스트

핵심 검증 포인트:
    - config.yaml 한 곳만 바꾸면 AppConfig에 그대로 반영되는지
    - CLI 인자(override)가 주어지면 config.yaml 값을 덮어쓰는지
    - CLI 인자가 없으면(None) config.yaml 값이 유지되는지
    - config.yaml이 없어도 에러 없이 기본값으로 동작하는지
"""

from __future__ import annotations

import os
import tempfile

from autoqa.config_loader import (
    AccountCredentials,
    AppConfig,
    ConfigParseError,
    DEFAULT_LEARNED_PATHS_PATH,
    DEFAULT_OUTPUT_EXCEL_PATH,
    apply_cli_overrides,
    build_sessions,
    load_config,
)


def test_load_config_reads_yaml_values():
    yaml_content = """
target_url: "https://my-test-site.com"
provider: "claude"
api_key: "sk-test-123"
model: "claude-sonnet-4-6"
show_browser: true
output_excel_path: "/tmp/report.xlsx"
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(yaml_content)

        config = load_config(path)

        assert config.target_url == "https://my-test-site.com"
        assert config.provider == "claude"
        assert config.api_key == "sk-test-123"
        assert config.model == "claude-sonnet-4-6"
        assert config.show_browser is True
        assert config.output_excel_path == "/tmp/report.xlsx"


def test_empty_output_path_falls_back_to_os_agnostic_default():
    """
    output_excel_path를 빈 문자열로 두면, 리눅스 전용 절대경로가 아니라
    프로젝트 폴더(PROJECT_ROOT) 기준의 동적 경로로 떨어져야 한다.
    (Windows에서 '/mnt/...' 같은 경로가 기본값으로 남아있으면 OSError가 난다)
    """
    from autoqa.config_loader import PROJECT_ROOT

    yaml_content = """
target_url: "https://my-test-site.com"
output_excel_path: ""
learned_paths_path: ""
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(yaml_content)

        config = load_config(path)

        assert config.output_excel_path == DEFAULT_OUTPUT_EXCEL_PATH
        assert config.learned_paths_path == DEFAULT_LEARNED_PATHS_PATH
        # 기본 경로는 실행 중인 프로젝트 폴더를 기준으로 동적으로 결정되어야 한다
        # (어떤 OS의 어떤 사용자 폴더에 설치되든 항상 PROJECT_ROOT 하위를 가리켜야 함)
        assert config.output_excel_path.startswith(str(PROJECT_ROOT))
        assert config.learned_paths_path.startswith(str(PROJECT_ROOT))


def test_load_config_missing_file_returns_defaults():
    """config.yaml이 없으면 에러 없이 코드 기본값(AppConfig())을 반환해야 한다"""
    config = load_config("/path/that/does/not/exist.yaml")
    assert config.target_url == AppConfig.target_url
    assert config.provider == "mock"


def test_apply_cli_overrides_replaces_only_given_fields():
    """CLI 인자가 주어진 필드만 덮어쓰고, 나머지는 config.yaml 값을 유지해야 한다"""
    config = AppConfig(target_url="https://from-yaml.com", provider="mock", api_key=None)

    updated = apply_cli_overrides(config, target_url="https://from-cli.com", provider=None, api_key=None)

    assert updated.target_url == "https://from-cli.com"  # CLI 값으로 덮어써짐
    assert updated.provider == "mock"  # CLI에서 안 줬으니 yaml(여기선 기존) 값 유지


def test_apply_cli_overrides_with_no_overrides_keeps_yaml_values():
    """CLI 인자를 아예 안 주면(전부 None) config.yaml 값이 그대로 유지되어야 한다"""
    config = AppConfig(target_url="https://from-yaml.com", provider="claude", api_key="sk-yaml-key")

    updated = apply_cli_overrides(config, target_url=None, provider=None, api_key=None, model=None)

    assert updated.target_url == "https://from-yaml.com"
    assert updated.provider == "claude"
    assert updated.api_key == "sk-yaml-key"


def test_single_config_file_change_propagates_to_provider_and_url():
    """
    핵심 시나리오: config.yaml 하나만 바꾸면 target_url과 provider 선택이
    동시에 함께 바뀐다는 것을 검증한다 (요청하신 "한 곳만 바꾸면 전체 적용" 요건).
    """
    yaml_content = """
target_url: "https://changed-site.com"
provider: "gemini"
api_key: "test-gemini-key"
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(yaml_content)

        config = load_config(path)
        # CLI 인자 없이 그대로 사용 (apply_cli_overrides에 전부 None을 줘도 안 바뀌어야 함)
        config = apply_cli_overrides(config, target_url=None, provider=None, api_key=None, model=None)

        assert config.target_url == "https://changed-site.com"
        assert config.provider == "gemini"
        assert config.api_key == "test-gemini-key"


# ──────────────────────────────────────────────────────────────────────
# 계정 정보 (로그인 자동화용 user/admin 계정)
# ──────────────────────────────────────────────────────────────────────

def test_load_config_reads_account_credentials():
    yaml_content = """
target_url: "https://my-site.com"
provider: "mock"
accounts:
  user:
    username: "testuser01"
    password: "Passw0rd!23"
  admin:
    username: "admin01"
    password: "AdminPass!1"
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(yaml_content)

        config = load_config(path)

        assert config.user_account.username == "testuser01"
        assert config.user_account.password == "Passw0rd!23"
        assert config.admin_account.username == "admin01"
        assert config.admin_account.password == "AdminPass!1"


def test_load_config_missing_accounts_section_defaults_to_unset():
    """accounts 섹션이 없는 config.yaml도 에러 없이 동작해야 한다 (계정 미설정으로 간주)"""
    yaml_content = """
target_url: "https://my-site.com"
provider: "mock"
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(yaml_content)

        config = load_config(path)

        assert config.user_account.is_set() is False
        assert config.admin_account.is_set() is False


def test_build_sessions_returns_none_when_no_account_set():
    """user 계정조차 설정되지 않으면 build_sessions는 None을 반환해야 한다"""
    config = AppConfig()
    assert build_sessions(config) is None


def test_build_sessions_returns_single_user_session():
    """user만 설정되면 user 세션 1개만 만들어져야 한다"""
    config = AppConfig(user_account=AccountCredentials(username="testuser01", password="Passw0rd!23"))
    sessions = build_sessions(config)

    assert len(sessions) == 1
    assert sessions[0].name == "user"
    assert sessions[0].username == "testuser01"
    assert sessions[0].password == "Passw0rd!23"


def test_build_sessions_returns_both_admin_and_user_sessions():
    """admin과 user가 모두 설정되면 두 세션이 모두 만들어져야 한다"""
    config = AppConfig(
        user_account=AccountCredentials(username="testuser01", password="Passw0rd!23"),
        admin_account=AccountCredentials(username="admin01", password="AdminPass!1"),
    )
    sessions = build_sessions(config)

    names = [s.name for s in sessions]
    assert "user" in names
    assert "admin" in names
    admin_session = next(s for s in sessions if s.name == "admin")
    assert admin_session.username == "admin01"


def test_account_credentials_is_set_false_when_username_empty():
    assert AccountCredentials(username="", password="").is_set() is False
    assert AccountCredentials(username="someone", password="").is_set() is True


# ──────────────────────────────────────────────────────────────────────
# 깨진 YAML 파일에 대한 에러 처리
# ──────────────────────────────────────────────────────────────────────

def test_load_config_raises_friendly_error_on_broken_yaml():
    """
    경로에 백슬래시를 그대로 넣어 YAML 문법이 깨진 경우(실제 사용자가 겪은 사례),
    원시 yaml.YAMLError traceback이 아니라 ConfigParseError로 감싸서
    어떤 줄이 문제인지, 어떻게 고치면 되는지 알려주는 메시지를 내야 한다.
    """
    import pytest

    broken_yaml = 'target_url: "https://example.com"\n' \
                  'output_excel_path: "C:\\Users\\TTA\\Desktop\\report.xlsx"\n'

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(broken_yaml)

        with pytest.raises(ConfigParseError) as exc_info:
            load_config(path)

        message = str(exc_info.value)
        assert "번째 줄" in message
        assert "슬래시" in message


def test_load_config_with_forward_slash_path_does_not_raise():
    """슬래시(/)로 적은 경로는 YAML 파싱 에러 없이 정상 처리되어야 한다"""
    yaml_content = """
target_url: "https://example.com"
output_excel_path: "C:/Users/me/Desktop/report.xlsx"
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "config.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(yaml_content)

        config = load_config(path)  # 예외 없이 통과해야 함
        assert config.output_excel_path == "C:/Users/me/Desktop/report.xlsx"


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main([__file__, "-v"]))
