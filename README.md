# WebAutoQA-Tree

URL을 입력하면 사이트를 크롤링해 기능 리스트를 만들고, TC를 생성하고, 실제 브라우저로 테스트를 실행한 뒤 엑셀 리포트를 출력하는 AI 기반 블랙박스 QA 자동화 도구입니다.

AI 판단 로직은 Claude / GPT / Gemini 중 원하는 프로바이더로 교체할 수 있습니다. API 키가 없으면 `mock` 프로바이더로 구조와 로직을 먼저 확인할 수 있습니다.

---

## 전체 프로세스

```
[1단계] 사이트 크롤링 + 기능 리스트 생성
            ↓
[사람 검수] Excel에서 기능리스트 삭제/이름수정 → 저장
            ↓
[2단계] TC 생성 → 브라우저 자동 실행 → 엑셀 리포트
```

| 단계 | 내용 | 담당 |
|---|---|---|
| 1. 크롤링 | Playwright MCP로 사이트 BFS 탐색, AI가 기능을 대/중/소분류로 분류 | 자동 |
| 사람 검수 | Excel 열어서 불필요한 기능 삭제, 이름 수정, 저장 후 Enter | **사람** |
| 2. TC 생성 | 기능별 정상/경계/네거티브 TC를 AI가 생성 | 자동 |
| 3. 실행 | 접근성 트리 기반으로 AI가 액션 플랜 수립 → 실제 클릭/입력 | 자동 |
| 4. 리포팅 | PASS/FAIL/BLOCKED 결과를 엑셀로 저장 | 자동 |
| 5. HIR | BLOCKED 건에 대해 사람이 직접 경로를 입력해 학습 | **사람** (선택) |

---

## 빠른 시작

### 1. 설치

Python 3.10 이상과 Node.js 18 이상(npx 포함)이 필요합니다.

```bash
pip install -r requirements.txt
npx -y --package=@playwright/mcp@0.0.68 playwright install chromium
```

브라우저 연결은 `Python → MCP stdio → @playwright/mcp@0.0.68 → Chromium`입니다.
Python Playwright 패키지를 직접 사용하지 않습니다. `1_main.py`, `2_main.py`,
`explore*.py`는 공통 MCP 어댑터를 사용합니다. 실행할 때 서버가 자동으로 시작되고
종료되므로 별도 MCP 서버 등록은 필요하지 않습니다. 최초 실행은 npm 다운로드를 위해
인터넷 연결이 필요합니다.

각 사용자 컨텍스트마다 독립된 MCP 서버와 메모리 프로필을 사용하여 쿠키와 로그인 상태를
분리합니다. 접근성 정보는 `browser_snapshot`, 기존 locator/DOM 조작은
`browser_run_code`로 실행합니다. AI의 액션 플랜 생성 방식은 유지됩니다.
서버 도구 호환성을 위해 버전을 고정했으므로 임의로 `latest`로 변경하지 마세요.
공식 도구 명세: https://github.com/microsoft/playwright-mcp/tree/v0.0.68

`npx`가 PATH에 없다면 `AUTOQA_MCP_COMMAND`에 npx 실행 파일의 절대 경로를 지정할 수 있습니다.
Windows 예: `$env:AUTOQA_MCP_COMMAND = "C:\Program Files\nodejs\npx.cmd"`.

로컬 HTML은 `file://` 대신 localhost HTTP 서버로 제공하세요. 통합 테스트는
fixture HTTP 서버를 자동으로 시작하고 종료합니다.

### 2. config.yaml 설정

```yaml
target_url: "https://your-site.com"   # 테스트할 사이트 URL
provider: "claude"                     # mock | claude | gpt | gemini
api_key: "sk-ant-..."                  # 해당 프로바이더의 API 키
model: ""                              # 비워두면 프로바이더 기본 모델 사용

accounts:
  user:
    username: "testuser"               # 로그인 계정 (없으면 비워두기)
    password: "password"
```

### 3. 실행

```bash
# 1단계: 기능 리스트 탐색 + 검수
python 1_main.py

# 2단계: TC 생성 → 실행 → 리포트
python 2_main.py
```

---

## 사람이 해야 하는 항목

### 사전 설정 (필수)

`config.yaml`에서 다음 항목을 직접 입력해야 합니다.

| 항목 | 설명 |
|---|---|
| `target_url` | 테스트할 사이트 URL |
| `provider` | 사용할 AI (`claude` / `gpt` / `gemini`) |
| `api_key` | 해당 AI의 API 키 |
| `accounts.user.username` / `password` | 테스트에 사용할 로그인 계정 |

API 키 발급:
- Claude: [console.anthropic.com](https://console.anthropic.com) → API Keys
- GPT: [platform.openai.com/account/billing](https://platform.openai.com/account/billing) → 크레딧 충전 후 API Keys

## 참고 문서 활용 (선택)

테스트 대상 시스템의 기획서나 API 명세서가 있으면 AI가 더 정확한 기능 분류와 TC를 생성합니다.

- `input/document/` 폴더: 기획서, 명세서 (PDF, DOCX, TXT 등)
- `input/form/` 폴더: TC 형식 템플릿 (엑셀 등)

파일을 넣고 실행하면 자동으로 인식합니다.

---

### 기능 리스트 검수 (1단계 실행 중)

`1_main.py` 실행 시 AI가 기능 리스트 초안을 Excel로 저장합니다 (`outputs/feature_list.xlsx`).

```
기능리스트 초안이 Excel로 저장되었습니다: outputs/feature_list.xlsx

Excel 파일을 열어서 검토하세요:
  - 불필요한 기능 행 삭제
  - 기능명 수정 (해당 셀 직접 편집)
  - 행 추가 시 같은 컬럼 구조 유지

편집 완료 후 Excel을 저장(Ctrl+S)하세요.

Excel 편집 완료 후 Enter를 누르세요:
```

Excel을 저장하고 Enter를 누르면 검수가 완료됩니다. 이후에는 `2_main.py`만 반복 실행하면 됩니다 (기능 리스트를 다시 탐색할 필요 없음).

### 결과 확인 (2단계 완료 후)

`outputs/autoqa_report.xlsx`가 생성됩니다.

- **TC목록** 시트: 생성된 전체 TC 목록
- **테스트결과** 시트: PASS(초록) / FAIL(빨강) / BLOCKED(노랑) 색상 구분

FAIL 건: AI가 실패 원인을 서술란에 기재합니다.

BLOCKED 건: 요소를 찾지 못해 실행이 막힌 케이스입니다. 5단계(HIR)에서 직접 경로를 입력해 같은 URL에서는 이후 재사용할 수 있습니다.

---

## config.yaml 전체 옵션

```yaml
target_url: "https://example.com"

# AI 프로바이더: mock | claude | gpt | gemini
provider: "claude"

# API 키 (비워두면 환경변수 사용: ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY)
api_key: ""

# 모델명 (비워두면 프로바이더 기본값 사용)
model: ""

# 브라우저 창 표시 여부
show_browser: false

# 리포트 저장 경로 (비워두면 outputs/ 폴더에 자동 저장)
output_excel_path: ""

# 학습 경로 저장 위치 (비워두면 프로젝트 폴더에 자동 생성)
learned_paths_path: ""

accounts:
  user:
    username: ""
    password: ""
  admin:               # 관리자 권한 기능이 있을 때만 입력, 비워두면 세션 1개만 사용
    username: ""
    password: ""
```

명령줄 인자를 주면 그 실행에서만 config.yaml 값을 덮어씁니다.

```bash
python 1_main.py --url https://other-site.com --provider gpt --api-key sk-xxxx
python 2_main.py --url https://other-site.com --provider gpt --api-key sk-xxxx
```

---

## 프로바이더별 패키지 설치

```bash
pip install anthropic       # claude
pip install openai          # gpt
pip install google-genai    # gemini
```

| 프로바이더 | 기본 모델 |
|---|---|
| claude | `claude-sonnet-4-6` |
| gpt | `gpt-4o` |
| gemini | `gemini-flash-latest` |

---

## 폴더 구조

```
autoqa-tree/
├── config.yaml                  # 설정 파일 (URL, API키, 계정 등)
├── 1_main.py                    # 1단계: 크롤링 + 기능 리스트 검수
├── 2_main.py                    # 2~5단계: TC생성 → 실행 → 리포트 → HIR
├── input/
│   ├── document/                # 기획서, 명세서 (선택)
│   └── form/                    # TC 형식 템플릿 (선택)
├── feature_trees/               # 검수 완료된 기능 리스트 JSON (자동 생성)
├── outputs/                     # 리포트 엑셀, 스크린샷 (자동 생성)
├── autoqa/
│   ├── config_loader.py
│   ├── core/
│   │   ├── models.py            # 데이터 모델
│   │   └── orchestrator.py      # 워크플로우 오케스트레이터
│   ├── modules/
│   │   ├── tree_explorer.py     # 크롤링 + 검수 게이트
│   │   ├── page_snapshot.py     # 접근성 트리 추출
│   │   ├── tc_generator.py      # TC 생성
│   │   ├── cross_session_runner.py  # 실제 클릭/실행
│   │   ├── excel_reporter.py    # 리포트 생성
│   │   └── hir_agent.py         # HIR (학습)
│   ├── ai_providers/
│   │   ├── base_provider.py     # 공통 프롬프트/파싱
│   │   ├── claude_provider.py
│   │   ├── gpt_provider.py
│   │   ├── gemini_provider.py
│   │   └── factory.py
│   └── utils/
│       ├── ai_client.py         # AIClient 인터페이스 + MockAIClient
│       └── logger.py
└── tests/
```

---

## 동작 방식과 한계

실행 단계(3단계)는 사이트 HTML 구조를 미리 알지 못해도 동작합니다. Playwright 접근성 트리에서 버튼/입력창/링크의 이름과 역할을 추출하고, AI가 TC 시나리오에 맞는 조작 순서를 판단해 실제로 클릭·입력합니다.

렌더링을 위해 반복 클릭하거나 같은 화면으로 AI 계획을 여러 번 요청하지 않습니다.
- 페이지마다 `networkidle`과 고정 1.5초를 기다리던 처리를 없애고, 화면의 로딩 상태만 조건부로 확인합니다.
- AI 계획은 TC별 세션 실행에서 1회 요청합니다. 빈 계획·확신 부족·실행 실패는 BLOCKED로 기록합니다.
- 실패한 클릭을 강제로 재시도하거나, 일부 실행한 계획 전체를 다시 실행하지 않습니다.
- 다음 단계의 요소가 늦게 나타나면 MCP 내부 Playwright locator가 표시·활성화 조건을 기다립니다.
- 로그인은 후보를 읽어 확인한 후 한 번 제출합니다. 실패 후 다른 버튼이나 Enter로 다시 제출하지 않습니다.

SPA 탐색은 링크·내비게이션 메뉴·탭만 열고, 본문의 일반 버튼이나 로그아웃은 누르지 않습니다.
메뉴를 열어 화면을 발견하는 SPA 탐색, 접근성 정보에 빠진 커스텀 컨트롤 추출,
실행 결과에 대한 AI 판정은 유지됩니다. API 호출 제한을 위한 대기와 데스크톱 캡처의
창 전환 대기는 렌더링 재시도와 다른 목적이므로 유지됩니다.

다음 케이스는 자동 실행이 막힐 수 있습니다.

- 텍스트 없이 아이콘만 있는 버튼
- 동일 이름의 요소가 여러 개 존재
- iframe / Shadow DOM 내부 요소
- CAPTCHA

이런 경우는 BLOCKED로 분류됩니다. 5단계(HIR)에서 사람이 한 번 경로를 입력하면 같은 URL에서는 해당 경로가 재사용됩니다.

---

## 현재 진행중인 문제점

**대부분의 TC가 BLOCKED로 나옴**

렌더링 지연은 `page_snapshot.py`의 조건부 준비 확인으로 처리합니다. 빈 화면, 로딩 문구, `aria-busy` 또는 불확정 진행 표시가 유지되면 최대 8초 후 중단합니다. 앱이 로딩 상태를 표시하지 않고 나중에 내용을 바꾸는 경우에는 해당 앱의 준비 조건을 추가해야 합니다. iframe 내부 요소나 라벨 없는 버튼, 실제 요소 이름과 다른 계획도 BLOCKED의 원인이 될 수 있습니다.

**`BrowserType.launch: Executable doesn't exist`**

Playwright 브라우저 실행파일이 없는 상태입니다.

```bash
npx -y --package=@playwright/mcp@0.0.68 playwright install chromium
```

**`OSError: [WinError 123]`**

`config.yaml`의 경로 항목에 Linux 스타일 경로(`/home/...`)가 있을 때 Windows에서 발생합니다. 해당 항목을 빈 문자열로 두면 자동 처리됩니다.

---

## 테스트 실행

```bash
PYTHONPATH=. python -m pytest tests/ -v
```

- `test_core_workflow.py`: 검수 게이트, TC 포맷, 엑셀 출력 등 핵심 로직 (브라우저 불필요)
- `test_config_loader.py`: config.yaml 로딩, CLI 인자 우선순위
- `test_feature_tree_store.py`: 기능 리스트 저장/로드
- `test_real_execution.py`: 실제 Chromium으로 로그인, 클릭, PASS/FAIL/BLOCKED 판정

---

## 새 AI 프로바이더 추가

1. `autoqa/ai_providers/my_provider.py` 생성
2. `BaseLLMProvider` 상속
3. `async def _complete(self, system: str, user_prompt: str) -> str` 구현
4. `factory.py`의 `PROVIDER_REGISTRY`에 등록


### 로그인 후 첫 동작 지정·기억 (선택, 1단계 전용)

`python 1_main.py` 실행 시 저장된 첫 동작이 없으면 다음 선택지가 표시됩니다.

- **1번**: 메뉴/버튼 이름을 입력하면 로그인 후 자동으로 한 번 클릭합니다.
- **2번**: 로그인 후 브라우저에서 직접 한 번 클릭하고 터미널에서 Enter를 누릅니다.
  클릭한 요소를 기록하고, 이번 실행에서는 다시 누르지 않은 채 탐색을 시작합니다.
- **Enter**: 첫 동작 지정 없이 기존 탐색을 진행합니다.

성공한 첫 동작은 `.exploration_starts.json`에 사이트 URL별로 저장됩니다.
다음 실행에서는 값이 있으므로 묻거나 직접 조작할 필요 없이 자동 클릭합니다.
2번을 선택해도 저장된 값이 있으면 자동 클릭하며, 다시 기록하려면 초기화하세요.
비대화형 실행에서 저장값/설정이 없으면 선택 질문 없이 건너뜁니다.

```powershell
# 이름을 직접 지정 (성공하면 저장)
python 1_main.py --first-click "사업관리"

# 저장값이 없으면 직접 한 번 클릭해 기록
python 1_main.py --manual-start

# 현재 사이트의 저장값을 지우고 새로 직접 기록
python 1_main.py --reset-first-action --manual-start

# 이번 실행만 첫 동작 건너뛰기 (저장값은 유지)
python 1_main.py --skip-first-action
```

직접 기록할 때는 브라우저가 자동으로 표시됩니다. 로그인된 같은 탭에서 원하는
요소를 한 번 클릭한 뒤 터미널에서 Enter를 누르세요. 첫 클릭만 기록합니다.
새 탭이나 iframe 내부 클릭은 기록 대상으로 지원하지 않습니다.
요소 이름과 선택자를 저장하며 비밀번호나 입력값은 저장하지 않습니다.
화면 구조가 바뀌어 재실행이 실패하면 초기화하고 다시 기록하세요.

`config.yaml`에 이름을 미리 넣어 둘 수도 있습니다. 명령줄의 이름 > 설정의 이름 >
사이트별 저장값 순서로 적용됩니다. `--reset-first-action`은 이번 실행에서 설정의 이름도 무시합니다.

```yaml
exploration_start:
  mode: none     # none: 저장값 사용 또는 선택 / click: 지정 이름 / manual: 값이 없으면 직접 기록
  target: ""     # 예: "사업관리"
```

첫 동작은 로그인 후 첫 스냅샷 수집 전에 실행되며 실패하면 탐색을 중단합니다.
계정이 없으면 사이트를 연 직후 적용됩니다. 첫 화면 지정은 탐색 범위를 제한하는
기능은 아니며 `2_main.py`의 TC 실행에는 적용되지 않습니다.
# AI 앱에서 MCP 서버로 사용

설치 가능한 공통 stdio MCP 서버를 제공합니다. 프로젝트 폴더에서
`python -m pip install ".[gpt]"`로 설치한 뒤 AI 앱에 연결하세요.
설정 예시와 사용 순서는 [MCP 설치 안내](docs/mcp.md)를 참고하세요.
기존 `python 1_main.py`, `python 2_main.py`도 계속 사용할 수 있습니다.
