# 공통 MCP 서버 설치

로컬 stdio MCP 서버를 지원하는 AI 앱에서 사용할 수 있습니다.
Python 3.11 이상, Node.js와 npx, Chromium이 필요합니다.
브라우저 제어에는 기존과 동일하게 Playwright MCP를 사용합니다.

프로젝트 폴더에서 설치하세요. GPT 대신 다른 제공자를 사용하면
`.[claude]` 또는 `.[gemini]`를 설치합니다.

```powershell
python -m pip install ".[gpt]"
npx -y playwright install chromium
```

별도 작업 폴더를 사용할 경우 `config.example.yaml`을 그 폴더의
`config.yaml`로 복사하여 URL, 제공자, 로그인 계정을 설정하세요.
기존 프로젝트 폴더와 config.yaml을 그대로 사용해도 됩니다.
API 키는 해당 제공자의 환경변수 또는 로컬 config.yaml에 설정합니다.
AI 앱의 구독/모델을 자동으로 공유하지 않으며 내부 분석 API 비용은 별도입니다.
`mock` 제공자는 연결 테스트용이며 실제 AI 품질 검증용이 아닙니다.

AI 앱의 MCP 설정에 다음 항목을 추가합니다. 앱마다 설정 파일 위치/바깥 구조는
다를 수 있습니다. command에는 패키지를 설치한 Python의 **절대 경로**를 넣으세요.

```json
{
  "mcpServers": {
    "autoqa": {
      "command": "C:/Users/TTA/AppData/Local/Python/pythoncore-3.14-64/python.exe",
      "args": [
        "-m", "autoqa.mcp_server",
        "--workspace", "C:/Users/TTA/Desktop/autoqa-tree"
      ]
    }
  }
}
```

Node.js 설치 후에는 AI 앱을 재시작하여 PATH가 반영되게 하세요.
필요하면 서버 환경변수 `AUTOQA_MCP_COMMAND`에 npx.cmd 절대 경로를 지정합니다.
`autoqa-mcp --workspace 경로`도 같은 서버를 시작합니다.
터미널에서 실행하면 MCP 요청을 기다리는 것이 정상입니다.

## 사용 흐름

1. `get_status`: 연결 및 설정 확인 (비밀번호/API 키 반환 없음).
2. `explore_site`: 탐색 시작. 선택적으로 `first_click`에 정확한 메뉴 이름 지정.
3. `get_job`: 반환된 작업 ID로 완료 확인. 수 초 간격으로 조회.
4. `get_feature_tree`: 결과를 사용자에게 보여주고 `review_features`로 삭제/이름 변경/확정.
5. `generate_test_cases` → `get_job` → `get_test_cases`: 생성한 TC 검토.
6. `run_tests(case_ids=[...])`: 선택한 TC 실행 → `get_job`으로 Excel 경로 확인.

앱에 “설정된 사이트를 탐색하고 기능 목록을 보여줘”라고 요청하여 시작할 수 있습니다.
테스트 실행은 실제 사이트에 입력/등록 등 변경을 일으킬 수 있으므로 실행할 TC를
검토하세요. 추가 발견 TC는 결과 JSON에 기록하고 자동 실행하지 않습니다.
BLOCKED 항목은 그대로 보고하며 가상의 수동 해결 경로를 학습하지 않습니다.

현재 서버는 한 번에 작업 하나를 실행합니다. 작업 상태/ID는 서버가 종료되면
사라지고 실행 중 작업은 취소됩니다. 완료된 기능 트리, TC, 결과 JSON/Excel은
workspace에 남습니다. 같은 workspace에 서버 여러 개를 동시에 연결하지 마세요.
MCP 결과 파일은 로컬 경로이며 호스트 앱이 로컬 파일 열기를 지원해야 열 수 있습니다.

수동 첫 클릭 녹화는 터미널 입력이 필요하므로 기존 `python 1_main.py`에서
먼저 기록하세요. MCP는 저장된 클릭을 재사용하거나 `first_click`으로 지정합니다.
참고 문서는 workspace의 `input/document`, 형식 문서는 `input/form`에서 읽습니다.
MCP 보고서는 workspace의 `outputs`에 저장하며 기존 CLI의 사용자 지정 출력 경로는
MCP 모드에서는 적용하지 않습니다.

## 배포

```powershell
python -m pip wheel . --no-deps -w dist
# 다른 컴퓨터에서 wheel과 필요한 AI 제공자 의존성 설치
python -m pip install "./dist/autoqa_tree-0.1.0-py3-none-any.whl[gpt]"
```

wheel에는 autoqa Python 패키지만 포함합니다. config.yaml, 계정, API 키,
문서, 테스트 결과는 포함하지 않습니다. PyPI 공개 배포나 AI 앱 설정 자동 변경은
수행하지 않습니다. 기존 `1_main.py`, `2_main.py` 실행 방식도 유지됩니다.

구현 기준: [공식 MCP Python SDK v1 문서](https://py.sdk.modelcontextprotocol.io/v1/).
