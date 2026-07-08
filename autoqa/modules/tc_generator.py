"""
2단계: 동적 필터링 기반 엑셀 네이티브 TC 생성

기획서 규칙:
    - 확정된 기능 리스트의 '실재하는 기능'에 대해서만 100% 조건 커버리지 TC 생성
    - 포맷: 대분류 | 중분류 | 소분류 | TC_ID | 테스트 시나리오 | 입력 | 기대 출력
    - 셀 내 줄바꿈은 세미콜론(;)으로 처리
    - 시나리오는 "~지 확인", 기대 출력은 "~됨을 확인함" 어미 규칙 준수
    - 로그인/입력 필드/파일 업로드 감지 시 네거티브 TC(SQLi, XSS, 확장자 제한 등) 자동 주입
"""

from __future__ import annotations

import asyncio
import re

from autoqa.core.models import FeatureNode, FeatureTree, TestCase
from autoqa.utils.ai_client import AIClient
from autoqa.utils.logger import get_logger

# TC 생성 요청 사이 최소 대기 시간(초). TPM 한도 초과 예방용.
_TC_GEN_INTERVAL_SECONDS = 1.0

logger = get_logger(__name__)

# 동적 필터링: 어떤 키워드가 보이면 해당 보안 네거티브 케이스를 주입할지 판단하는 규칙
LOGIN_KEYWORDS = ["로그인", "login", "인증", "sign in"]
INPUT_FIELD_KEYWORDS = ["입력", "검색", "댓글", "작성", "등록", "form", "input"]
FILE_UPLOAD_KEYWORDS = ["업로드", "upload", "첨부", "이미지 등록"]

SCENARIO_SUFFIX_PATTERN = re.compile(r"확인$")
EXPECTED_SUFFIX_PATTERN = re.compile(r"확인함$")


class TCFormatError(Exception):
    """생성된 TC가 포맷 가이드라인(어미 규칙 등)을 위반했을 때 발생"""


class TCGenerator:
    """2단계 모듈: 확정된 기능 리스트를 받아 엑셀 네이티브 TC 목록을 생성한다"""

    def __init__(self, ai_client: AIClient) -> None:
        self._ai_client = ai_client

    @staticmethod
    def _detect_flags(feature: FeatureNode) -> tuple[bool, bool, bool]:
        """기능명/URL을 보고 로그인·입력필드·파일업로드 여부를 동적으로 감지한다"""
        haystack = f"{feature.name} {feature.url or ''}".lower()
        has_login = any(k.lower() in haystack for k in LOGIN_KEYWORDS)
        has_input = any(k.lower() in haystack for k in INPUT_FIELD_KEYWORDS)
        has_upload = any(k.lower() in haystack for k in FILE_UPLOAD_KEYWORDS)
        return has_login, has_input, has_upload

    async def generate_for_tree(self, tree: FeatureTree) -> list[TestCase]:
        """
        확정(검수 완료)된 기능 트리 전체를 순회하며 TC를 생성한다.
        대분류/중분류 노드는 건너뛰고 실제 동작 단위인 소분류(leaf)만 대상으로 한다.
        대/중/소분류는 feature_list 계층에서 그대로 가져오고, TC_ID는 TC_NNN-NNN 형식으로 부여한다.
        """
        all_cases: list[TestCase] = []
        leaves_with_hierarchy = tree.leaf_features_with_hierarchy()
        total = len(leaves_with_hierarchy)

        for feature_seq, (feature, ancestors) in enumerate(leaves_with_hierarchy, 1):
            # 계층 깊이에 따라 대/중/소분류 결정
            major = ancestors[0].name if len(ancestors) >= 1 else feature.name
            middle = ancestors[1].name if len(ancestors) >= 2 else (ancestors[0].name if ancestors else feature.name)
            minor = feature.name

            has_login, has_input, has_upload = self._detect_flags(feature)
            result = await self._ai_client.generate_test_cases(
                feature, has_login=has_login, has_input_field=has_input, has_file_upload=has_upload
            )

            for tc_idx, tc in enumerate(result.test_cases, 1):
                tc.major = major
                tc.middle = middle
                tc.minor = minor
                tc.tc_id = f"TC_{feature_seq:03d}-{tc_idx:03d}"
                self._validate_format(tc)

            all_cases.extend(result.test_cases)
            logger.info("[TC생성] %d/%d 완료: %s (%d개)", feature_seq, total, feature.name, len(result.test_cases))
            if feature_seq < total:
                await asyncio.sleep(_TC_GEN_INTERVAL_SECONDS)

        return all_cases

    async def generate_for_features(self, features: list[FeatureNode]) -> list[TestCase]:
        """동적 발견된 신규 기능 목록에 대해서만 TC를 생성한다."""
        all_cases: list[TestCase] = []
        for feature in features:
            leaf_features = feature.flatten_leaves()
            for i, leaf in enumerate(leaf_features):
                has_login, has_input, has_upload = self._detect_flags(leaf)
                result = await self._ai_client.generate_test_cases(
                    leaf, has_login=has_login, has_input_field=has_input, has_file_upload=has_upload
                )
                for tc in result.test_cases:
                    self._validate_format(tc)
                all_cases.extend(result.test_cases)
                if i < len(leaf_features) - 1:
                    await asyncio.sleep(_TC_GEN_INTERVAL_SECONDS)
        return all_cases

    @staticmethod
    def _validate_format(tc: TestCase) -> None:
        """포맷 가이드라인(어미 규칙) 위반 시 예외를 던진다."""
        if not SCENARIO_SUFFIX_PATTERN.search(tc.scenario):
            logger.warning(
                "[포맷 경고] [%s] 시나리오 어미 불일치: '%s'", tc.tc_id, tc.scenario[-30:]
            )
            raise TCFormatError(f"[{tc.tc_id}] 시나리오 어미 불일치: {tc.scenario}")
        if not EXPECTED_SUFFIX_PATTERN.search(tc.expected_output):
            logger.warning(
                "[포맷 경고] [%s] 기대출력 어미 불일치: '%s'", tc.tc_id, tc.expected_output[-30:]
            )
            raise TCFormatError(f"[{tc.tc_id}] 기대출력 어미 불일치: {tc.expected_output}")


def join_multiline_cell(lines: list[str]) -> str:
    """기획서 규칙: 셀 내 줄바꿈은 세미콜론으로 처리"""
    return ";".join(line.strip() for line in lines if line.strip())
