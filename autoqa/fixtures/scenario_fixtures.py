"""
기능별 구체적 시나리오 fixture

데모/Mock 단계에서 "정상 입력", "[PLACEHOLDER] 실행 로직 미구현" 같은
뭉뚱그린 텍스트 대신, 실제 QA 문서에 들어갈 법한 구체적인 값과
UI 액션 시퀀스를 제공하기 위한 데이터 모음이다.

ai_client.py(TC 생성 시 input_data 채우기)와
cross_session_runner.py(재현 경로 채우기)가 둘 다 이 fixture를 참조하므로
"실제 입력값"과 "실제 재현 경로"가 항상 같은 시나리오를 가리키게 된다.

실제 서비스 연동 시에는 이 파일을 사이트별 시나리오 정의로 교체하면 된다.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class UIStep:
    """재현 경로의 UI 액션 1단계 (클릭/선택/입력 등 1개 액션과 1:1 대응)"""
    action: str       # 예: "클릭", "선택", "입력", "확인"
    target: str        # 예: "로그인 버튼", "프로필 이미지 업로드 영역"
    value: str | None = None  # 입력값이 있는 경우 (예: 아이디 "testuser01")

    def render(self, step_no: int) -> str:
        if self.value is not None:
            return f"{step_no}.{self.target}에 '{self.value}' {self.action}"
        return f"{step_no}.{self.target} {self.action}"


@dataclass
class ScenarioFixture:
    """하나의 입력 케이스(정상/경계/누락/네거티브)에 대응하는 구체적 데이터"""
    input_summary: str             # 엑셀 '입력' 컬럼에 들어갈 구체값 (세미콜론 결합 가능)
    ui_steps: list[UIStep] = field(default_factory=list)

    def reproduction_path(self) -> list[str]:
        """오케스트레이터/리포터가 그대로 쓰는 번호 매김 재현 경로 리스트"""
        return [step.render(i) for i, step in enumerate(self.ui_steps, start=1)]


# ──────────────────────────────────────────────────────────────────────
# 기능명(FeatureNode.name) -> 케이스 종류별 구체 fixture
# ──────────────────────────────────────────────────────────────────────
# 케이스 종류 키: "normal" / "boundary" / "missing_required" /
#                "sql_injection" / "xss" / "invalid_extension"

LOGIN_FIXTURES: dict[str, ScenarioFixture] = {
    "normal": ScenarioFixture(
        input_summary="아이디: testuser01;비밀번호: Passw0rd!23",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("입력", "아이디 입력 필드", "testuser01"),
            UIStep("입력", "비밀번호 입력 필드", "Passw0rd!23"),
            UIStep("클릭", "'로그인' 버튼"),
        ],
    ),
    "boundary": ScenarioFixture(
        input_summary="아이디: a (최소 1자);비밀번호: P@ssw0rd123456789012345678901234 (최대 32자)",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("입력", "아이디 입력 필드", "a"),
            UIStep("입력", "비밀번호 입력 필드", "P@ssw0rd123456789012345678901234"),
            UIStep("클릭", "'로그인' 버튼"),
        ],
    ),
    "missing_required": ScenarioFixture(
        input_summary="아이디: testuser01;비밀번호: (공란)",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("입력", "아이디 입력 필드", "testuser01"),
            UIStep("선택", "비밀번호 입력 필드", "(입력하지 않음)"),
            UIStep("클릭", "'로그인' 버튼"),
        ],
    ),
    "sql_injection": ScenarioFixture(
        input_summary="아이디: ' OR '1'='1;비밀번호: ' OR '1'='1",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("입력", "아이디 입력 필드", "' OR '1'='1"),
            UIStep("입력", "비밀번호 입력 필드", "' OR '1'='1"),
            UIStep("클릭", "'로그인' 버튼"),
        ],
    ),
    "xss": ScenarioFixture(
        input_summary="아이디: <script>alert(1)</script>;비밀번호: Passw0rd!23",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("입력", "아이디 입력 필드", "<script>alert(1)</script>"),
            UIStep("입력", "비밀번호 입력 필드", "Passw0rd!23"),
            UIStep("클릭", "'로그인' 버튼"),
        ],
    ),
}

PROFILE_UPLOAD_FIXTURES: dict[str, ScenarioFixture] = {
    "normal": ScenarioFixture(
        input_summary="파일: profile_photo.jpg (2.3MB, JPEG)",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("이동", "상단 메뉴바 '마이페이지'"),
            UIStep("클릭", "'프로필 이미지 변경' 버튼"),
            UIStep("선택", "파일 선택 창에서 파일", "profile_photo.jpg"),
            UIStep("클릭", "'열기' 버튼"),
            UIStep("클릭", "'저장' 버튼"),
        ],
    ),
    "boundary": ScenarioFixture(
        input_summary="파일: max_size_limit.png (10.0MB, 업로드 허용 최대 용량)",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("이동", "상단 메뉴바 '마이페이지'"),
            UIStep("클릭", "'프로필 이미지 변경' 버튼"),
            UIStep("선택", "파일 선택 창에서 파일", "max_size_limit.png"),
            UIStep("클릭", "'열기' 버튼"),
            UIStep("클릭", "'저장' 버튼"),
        ],
    ),
    "missing_required": ScenarioFixture(
        input_summary="파일: (선택하지 않음)",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("이동", "상단 메뉴바 '마이페이지'"),
            UIStep("클릭", "'프로필 이미지 변경' 버튼"),
            UIStep("클릭", "파일 선택 없이 '저장' 버튼"),
        ],
    ),
    "invalid_extension": ScenarioFixture(
        input_summary="파일: malware.exe (허용되지 않은 확장자)",
        ui_steps=[
            UIStep("접속", "앱"),
            UIStep("이동", "상단 메뉴바 '마이페이지'"),
            UIStep("클릭", "'프로필 이미지 변경' 버튼"),
            UIStep("선택", "파일 선택 창에서 파일", "malware.exe"),
            UIStep("클릭", "'열기' 버튼"),
        ],
    ),
}

# 기능명 -> 해당 기능의 fixture 묶음
FEATURE_FIXTURE_MAP: dict[str, dict[str, ScenarioFixture]] = {
    "아이디/비밀번호 로그인": LOGIN_FIXTURES,
    "로그인": LOGIN_FIXTURES,
    "프로필 이미지 업로드": PROFILE_UPLOAD_FIXTURES,
    "프로필 관리": PROFILE_UPLOAD_FIXTURES,
}


def get_fixture(feature_name: str, case_key: str) -> ScenarioFixture | None:
    """기능명과 케이스 종류로 구체 fixture를 조회한다. 매핑이 없으면 None."""
    bucket = FEATURE_FIXTURE_MAP.get(feature_name)
    if not bucket:
        return None
    return bucket.get(case_key)


def get_default_fixture(case_key: str) -> ScenarioFixture:
    """매핑되지 않은 신규 기능에 대한 안전한 기본 fixture (완전 placeholder보다는 구체적인 형태 유지)"""
    defaults: dict[str, ScenarioFixture] = {
        "normal": ScenarioFixture(
            input_summary="기본 정상값 1건",
            ui_steps=[UIStep("접속", "앱"), UIStep("클릭", "해당 기능 진입 버튼"), UIStep("클릭", "'확인' 버튼")],
        ),
        "boundary": ScenarioFixture(
            input_summary="허용 경계값 1건",
            ui_steps=[UIStep("접속", "앱"), UIStep("클릭", "해당 기능 진입 버튼"), UIStep("입력", "경계값 입력 필드", "경계값")],
        ),
        "missing_required": ScenarioFixture(
            input_summary="필수값 미입력",
            ui_steps=[UIStep("접속", "앱"), UIStep("클릭", "해당 기능 진입 버튼"), UIStep("클릭", "필수값 없이 '확인' 버튼")],
        ),
        "sql_injection": ScenarioFixture(
            input_summary="' OR '1'='1",
            ui_steps=[UIStep("접속", "앱"), UIStep("입력", "입력 필드", "' OR '1'='1"), UIStep("클릭", "'확인' 버튼")],
        ),
        "xss": ScenarioFixture(
            input_summary="<script>alert(1)</script>",
            ui_steps=[UIStep("접속", "앱"), UIStep("입력", "입력 필드", "<script>alert(1)</script>"), UIStep("클릭", "'확인' 버튼")],
        ),
        "invalid_extension": ScenarioFixture(
            input_summary="malware.exe",
            ui_steps=[UIStep("접속", "앱"), UIStep("선택", "파일 선택 창에서 파일", "malware.exe"), UIStep("클릭", "'열기' 버튼")],
        ),
    }
    return defaults[case_key]
