# Second Brain

Second Brain은 원본 보존·출처 추적·충돌 관리·복구 가능성을 우선하는 로컬 개인 지식 엔진이다. Ubuntu에서 엔진과 데이터 저장소를 운영하고, macOS에서는 네이티브 메뉴바 앱으로 기록·파일 업로드·폴더 동기화·검색·브리핑을 사용한다.

## 제공 인터페이스

- CLI: 운영·진단·백업·복원
- MCP: 검색, 페이지 읽기, 최근 변경, 충돌 조회, 기억 추가, 즉시 `sb_run`
- Web: 기억, 드래그 앤 드롭 파일 업로드, 검색, 충돌 해결, 상태·메트릭
- macOS 14+ SwiftUI 앱: 메뉴바, Finder 드롭, 선택 폴더 자동 동기화, Notification Center 브리핑, SSH 터널, Keychain

## Ubuntu 빠른 설치

```bash
cd /home/jm/orca/projects/second-brain-app
uv tool install --force .

mkdir -p ~/.config/second-brain
install -m 0600 config.example.toml ~/.config/second-brain/config.toml

SB_CONFIG=~/.config/second-brain/config.toml sb init
SB_CONFIG=~/.config/second-brain/config.toml sb doctor

./deploy/install-systemd-user.sh
```

활성화되는 사용자 서비스:

```text
second-brain-web.service       127.0.0.1:8765 웹/API
second-brain.timer             매시간 지식 처리
second-brain-backup.timer      매일 백업
```

확인:

```bash
systemctl --user status second-brain-web.service
curl http://127.0.0.1:8765/health
```

## 기본 설정

`~/.config/second-brain/config.toml`:

```toml
vault_root = "../../.local/share/second-brain/vault"

[llm]
argv_template = ["claude", "-p", "{prompt}"]
prompt_version = "v1"
model_id = "claude-cli"
external = true

[search]
hybrid = false

[[sources]]
id = "inbox"
adapter = "inbox-documents"
llm_policy = "allow"
sensitive = "mask"
```

외부 LLM에 보낼 수 없는 소스는 `llm_policy = "deny"` 또는 로컬 모델과 함께 `local-only`로 설정한다.

수집 원본의 owner/project 분류는 선택적인 `[source_access.<source id>]`에 명시한다. 예를 들어 별도로 설정한 `docs` 원본에는 다음을 사용할 수 있다.

```toml
[source_access.docs]
owner = "principal:owner"
projects = ["project:alpha"]
policy_revision = "policy:1"
```

일반 wiki 컴파일은 실제 입력 원본 및 이전 페이지의 요구 분류를 원장 `page_access`에 커밋 본문 해시와 함께 보존한다. 출처가 확인되지 않는 본문이나 미분류 원본이 섞이면 불완전 상태로 남는다. 이는 분류 추적이며 MCP 접근 권한 검사는 아니다. [페이지 출처 구현과 남은 범위](docs/archive/2026-09-10-audits/PAGE-ACCESS-PROVENANCE-2026-09-09.md)를 참고한다.


프로젝트 목록은 중복 없이 정렬하며 최대 64개다. 빈 목록은 owner 전용 분류를 뜻한다. 신규 처리 원본의 source ID·URI·내용 해시에 분류를 결합해 원장에 저장한다. 기존 분류를 바꾸면 `SOURCE_ACCESS_RECLASSIFICATION_REQUIRED`로 수집을 거부하며, 과거 무분류 원본을 자동 재분류하지 않는다. **현재 이 설정은 분류 기록 기능이며 MCP/API 접근 제어가 아니다.** 접근 claim·record/page 분류 결합과 범위 검사가 연결되기 전까지 기존 owner 프로필의 조회 범위는 그대로다.

의미 검색은 기본적으로 꺼져 있다. `[search] hybrid = true`와 사용 가능한 임베딩 모델을 설정하면 다음 관리형 세대 생성부터 인용 가능한 기억 레코드의 벡터를 함께 봉인한다. 이미 봉인된 세대는 설정 변경만으로 재색인되지 않는다. 모델이 없거나 맞지 않으면 일반 검색을 유지하며, 큰따옴표 검색은 정확 문구 검색으로 처리한다. 모델 품질·대용량 지연 검증과 운영 활성화 판단은 [의미 검색 인수 보고서](docs/archive/2026-09-10-audits/SEALED-VECTOR-ACCEPTANCE-2026-09-08.md)를 따른다.

`[search] min_similarity`로 의미 후보의 최소 cosine 점수를 지정할 수 있다. 범위는 -1부터 1이며 미설정 기본값 -1은 기존 후보를 유지한다. 일반 검색 결과에는 적용하지 않는다. 모델과 자료별 평가로 값을 정해야 하며, 높은 유사도가 원문에 답이 있음을 보장하지는 않는다. [실제 100질문 비교·최소 유사도 검증과 한계](docs/archive/2026-09-10-audits/SEMANTIC-RELEVANCE-2026-09-08.md).

수집 예산은 `[caps]`의 `max_new_units_per_run`(신규 고유 unit 수)과 `max_source_items_per_run`(원본 버전 처리 시도 수)으로 나눈다. 기본값은 각각 500이다. 파일 수 키를 생략한 이전 설정은 unit 제한값을 파일 수 상한으로도 계승한다. `sb ingest --limit N`은 파일 수만 조정하며 unit 제한은 그대로 적용한다.

한 원본이 전체 unit 예산을 넘으면 `INGEST_UNIT_BUDGET_EXCEEDED`와 종료 코드 1을 반환하고 원본을 보존한다. 해당 원본의 규모를 확인해 설정을 조정하거나 원본을 나눈 뒤 재실행한다. 잔여 예산에만 맞지 않는 원본은 `capped`로 남고 다음 실행에서 처리한다. [예산 계약과 인수](docs/archive/2026-09-10-audits/INGEST-BUDGET-CONTRACT-2026-09-08.md).

관리형 세대의 `sb run`은 세대 변경 전에 미완료 owner-effect를 먼저 복구한다. 복구 실패나 그 이후 새 삭제 상태와의 불일치는 그대로 차단하며 삭제 fence를 건너뛰지 않는다. 수집원 연결 장애만 있고 다른 수집원이 정상 스캔을 끝냈으면 새 항목이 없어도 `partial`로 기록하지만 종료 코드는 1이다. 연결 장애나 source-unavailable이 있으면 capped이거나 오류 비율이 실패 기준 아래여도 종료 코드 0으로 성공을 인증하지 않는다. 정상 완료한 수집원이 없으면 `failed`·종료 코드 1이다. 연결 장애는 `ConnectionError`·`TimeoutError` 및 psycopg의 `ConnectionException`·`ConnectionTimeout`으로 한정한다. 권한·데이터·검증·미분류 예외는 정상 형제가 있어도 `SOURCE_SCAN_FAILED`·종료 코드 1이며 예산 오류의 기존 차단도 유지한다. 연결 장애의 `run_stage.detail`에는 수집원 성공/실패 수와 안전한 진단을 남기며, 명시적 치명 오류의 기존 detail 문자열은 유지한다. `runs.log`의 원천 오류 줄에는 시각과 예외 종류만 남긴다. 부분 성공은 장애 수집원의 cursor나 삭제 상태를 성공으로 승격하지 않는다.

## macOS 앱

맥에 저장소를 체크아웃한 뒤:

```bash
cd clients/macos/SecondBrainMac
./Scripts/build-app.sh
./Scripts/install-app.sh
```

앱이 제공하는 필수 흐름:

```text
Finder 파일 드롭 → Ubuntu 업로드 → 즉시 sb run → 검색
선택 폴더 변경 → 자동 증분 동기화 → 중복 없는 수집
메뉴바 → 상태·동기화·즉시 실행·앱 열기
새 브리핑 → macOS Notification Center
```

상세 설정과 운영 방법은 [`MACOS-DESKTOP.md`](MACOS-DESKTOP.md)를 따른다.

## 주요 CLI

```bash
export SB_CONFIG="$HOME/.config/second-brain/config.toml"

sb remember "계약서는 수요일에 발송한다." --title "계약 일정"
sb run
sb search "계약서"
sb status --json
sb doctor
sb sources --json
sb retention --json
sb metrics --json
sb backup
sb verify-backup /path/to/second-brain-backup.tar.gz
```

여러 검색어는 모두 포함된 자료를 찾으며 어순은 달라도 된다. 예를 들어 `sb search "배포 오로라"`는 `오로라 배포는 목요일`을 찾는다. 입력한 문구가 연속으로 있는 결과를 먼저 표시한다. MCP는 모든 검색어가 같은 인용 레코드에 있는 경우만 반환한다. 조사·질문어를 자동으로 제거하거나 의역을 해석하는 검색은 아직 지원하지 않으므로 핵심 검색어를 사용한다.

연속된 문구만 찾으려면 검색 내용에 큰따옴표를 포함한다: `sb search '노을 "세 번 실패"'`. 이 예시는 `노을`과 정확한 문구 `세 번 실패`가 모두 있는 근거를 찾는다. 입력 한도는 4,096 UTF-8 bytes·32개 검색 그룹이며, 초과하거나 따옴표가 닫히지 않으면 오류가 반환된다. 큰따옴표 그룹 안의 `\"`는 따옴표 문자, `\\`는 역슬래시 문자로 처리한다.

전체 명령:

```text
init, ingest, compile, brief, run, status, rollback, doctor,
mcp, search, remember, retry, backup, verify-backup, restore, migrate,
resolve, web, sources, retention, gc, metrics
```

`sb backup`은 생성 후 임시 저장소로 복원하여 체크섬·원장·인용을 검사하고
`*.tar.gz.verified.json` 검증 기록을 남긴다. 기존 백업은 `verify-backup`으로 검사한다.
검증에는 복원용 추가 디스크 공간이 필요하며 임시 저장소는 검사 후 제거된다.
관리형 검증은 현재 provider·삭제 이력과 다른 백업을 복원 전에 거부한다.
운영 세대 활성화와 복원 권한 검사는 별도다. 출처가 없는 기존 백업은
준비 상태의 정상 근거로 사용하지 않으므로 새 백업을 생성해 검증한다.

복원 해제 작업공간의 중단 사본은 `sb maintain --once --restore-workspace /absolute/private/restore-work`
명령으로 정리할 수 있다. sanitizer에 전달한 동일한 0700 폴더를 명시한다. 진행 중인
복원은 기다리지 않고 `restore_workspace_busy: true`로 보고하며, 종료된 관리 사본 수는
`disposed_restore_workspaces`에 나온다. 옵션을 생략하면 해당 폴더를 찾거나 정리하지 않는다.
구형 이름의 복구 자료는 보존한다. 잠금을 사용하지 않는 구버전 복원 writer가 종료됐음을
확인한 뒤 사용해야 한다. 기본 운영 timer에 경로를 자동 추가하지 않는다.

웹의 `/health`는 프로세스 생존 여부, `/ready`는 작업·백업·요청 상태를 반환한다.
검증되지 않았거나 변경된 최신 백업, 오래된 성공 실행, 정체된 요청 등은
`/ready`에서 HTTP 503과 `reasons` 코드로 표시한다. 시간 기준은 설정할 수 있다.

```toml
[readiness]
max_run_age_hours = 48
max_backup_age_hours = 48
max_request_age_minutes = 15
failure_window_hours = 48
```

## MCP

자비스의 일반 여러 줄 기억은 명시적 `remember-schema5` 계약과 V3 요청을 사용한다. 기존 프로필은 유지한다. 새 후보 입력·`JARVIS_SECOND_BRAIN_CONTRACT_PROFILE` 설정·실제 검증과 운영 미배포 범위는 [V3 인수 보고서](docs/archive/2026-09-10-audits/REMEMBER-V3-ACCEPTANCE-2026-09-08.md)를 따른다.

일반 stdio 기본 프로필에는 `sb_search`, `sb_read_page`, `sb_recent_changes`, `sb_open_conflicts`, `sb_remember`, `sb_write_request`의 6개 도구가 있다. `remember-schema5`는 이 6개와 `sb_generation_status`, `sb_request_status`, `sb_resolve_memory_target`의 총 9개를 제공한다. `sb_run`은 desktop용 서버 표면에만 있으며 일반 stdio 목록에는 없다.

일반 stdio 기본 프로필과 desktop의 `sb_search`는 CLI처럼 관리형 active 세대를 reader lock으로 고정한다. 삭제 이력이 있어도 검증된 세대의 tombstone sequence/root가 현재 journal과 일치하면 검색하며, 검색 전후 불일치는 `TOMBSTONE_SET_STALE`로 실패 닫힘 처리한다. 오래된 백업을 active로 연결해 삭제를 복원하지 말고 정상 복원·재구축 절차로 journal과 세대를 일치시켜야 한다. 비관리형 vault에 삭제 이력이 있으면 여전히 `TOMBSTONE_FENCE_REQUIRED`다. 이 변경은 검색에만 적용하며 다른 레거시 읽기 도구의 genesis 제한은 유지한다.

`task30-schema3`, `task32-schema4`, `remember-schema5`, cancellation 및 scoped 프로필은 로컬 CLI 검색이 아닌 서명된 호출자 계약이다. 삭제 이후에는 최신 `read_fence`를 권한 있는 JARVIS 발급자에게 받아 전달해야 한다(읽기는 `purpose=memory_read`, `operation=read`, 현재 provider/sequence/root, 유효 서명·만료 필요). scoped 프로필에는 `access_claim`도 필요하다. `TOMBSTONE_FENCE_REQUIRED`는 fence 누락·잘못된 서명/용도를, `TOMBSTONE_SET_STALE`은 최신 journal 불일치를 뜻한다. 재시도 전에 fence를 갱신해야 하며 보호 비활성화나 서명 자동 생성으로 해결하지 않는다.

실제 Codex CLI와 Claude Code의 같은 기억 저장소 양방향 기록·회수는 [에이전트 클라이언트 인수 보고서](docs/archive/2026-09-10-audits/AGENT-CLIENT-MEMORY-ACCEPTANCE-2026-09-08.md)를 따른다. 이는 단일 소유자·삭제 이전의 격리 프로필 검증이며 프로젝트 접근 격리·자동 수집/문맥 주입·운영 연결을 보장하지 않는다.

Ubuntu 서버에 SSH로 연결하는 맥 MCP 설정 예:

```json
{
  "mcpServers": {
    "second-brain": {
      "command": "/usr/bin/ssh",
      "args": [
        "-T",
        "-o", "ClearAllForwardings=yes",
        "second-brain-web",
        "env",
        "SB_CONFIG=/home/jm/.config/second-brain/config.toml",
        "/home/jm/.local/bin/sb",
        "mcp"
      ]
    }
  }
}
```

기록 후 회수 흐름:

```text
sb_remember → 운영 배치 또는 명시적 CLI 처리 → sb_search → sb_read_page
```

`sb_remember` 응답은 inbox 접수이다. 일반 stdio 클라이언트는 이 응답만으로 검색 반영 완료를 알 수 없다. 명시적 처리에는 서버의 `sb ingest`와 `sb compile`을 사용하며, 실제 compile에는 설정된 LLM이 필요하다. 자비스의 승인된 쓰기·완료 확인 경로는 V3 인수 보고서의 요청/outbox 계약을 따른다.

## 데이터 구조

```text
vault/
├── wiki/                 생성된 지식 페이지
├── wiki/_proposed/       사람 편집을 보호한 AI 제안본
├── daily/                일일 브리핑
├── conflicts/            충돌과 사람의 해결 기록
├── inbox/                기억·업로드 대기 자료
├── raw/                  SHA-256 CAS 원본
└── .sb/                  SQLite 원장·검색 인덱스·메트릭
```

`raw/`와 `.sb/`는 Vault Git에서 제외되며 백업에는 포함된다.

## 개발 검증

Ubuntu 기본 게이트:

```bash
uv run ruff check sb tests
uv run basedpyright sb tests
uv run pytest -q --ignore=tests/test_embeddings.py
uv build
```

macOS 앱 게이트는 실제 맥에서 수행한다.

```bash
cd clients/macos/SecondBrainMac
swift test
./Scripts/build-app.sh
/usr/bin/codesign --verify --deep --strict "dist/Second Brain.app"
```

현재 Ubuntu 자동 검증은 macOS 앱의 소스·API·보안 계약을 검사한다. AppKit, SwiftUI, Notification Center, Keychain, ServiceManagement의 실제 런타임 인수는 Xcode가 설치된 macOS에서만 완료할 수 있다.

## 운영 원칙

- 단일 사용자·단일 Vault·단일 writer
- 웹 API는 Ubuntu loopback에만 바인딩
- 맥 연결은 SSH loopback 터널 권장
- 업로드는 10MiB 제한, 확장자 allowlist, 상대경로 검증, 원자적 저장
- 맥 폴더 동기화는 서버 방향 단방향이며 삭제를 전파하지 않음
- 자동 conflict 해결과 무승인 원본 삭제 금지
- Push는 명시적 요청 없이 수행하지 않음

## 범위 제한 record 조회 연결

관리형 vault와 JARVIS 공개키가 설정된 서버에 아래 명시적 설정을 추가하면 `scoped-record-read-v1` 연결로 동작한다. 이 연결은 서명된 `read_fence`와 `access_claim`을 요구하는 `sb_read_page`와 `sb_search`를 제공하며, 응답은 분류 검증된 records와 세대 정보다. 기존 전체 기능 클라이언트의 대체 프로필은 아니다.

```toml
[mcp_scoped_read]
principal = "principal:owner"
agent = "agent:jarvis"
session = "session:configured-session"
policy_revision = "policy:1"
```

v2는 `SB_MCP_CONTRACT_PROFILE=scoped-record-read-v2`로 명시적으로 선택하며 `sb_generation_status`도 제공한다. 상태 조회에는 `memory_status` 목적의 claim/fence와 파일 정책의 명시적 method 허용이 필요하다. [v2 계약·실제 검증](docs/archive/2026-09-10-audits/SCOPED-GENERATION-STATUS-2026-09-09.md)을 따른다.

이 값은 서버가 신뢰하는 연결 문맥이며 사용자 요청에서 복사하면 안 된다. 실제 발급기의 인증된 scope resolver와 맞춰야 한다. 파일 기반 제한 연결은 시작 시 선택한 설정 경로에서 매 조회 전후 정책·키 철회를 다시 읽는다. 누락·손상·조회 중 변경 또는 만료는 거부한다. 세션·provider·저장소 경로 변경에는 새 연결이 필요하다. semantic/hybrid 검색·쓰기·status·export·restore, 운영 권한 공급자와 다중 사용자 인증은 아직 연결되지 않았다. [구현과 실제 stdio 인수](docs/archive/2026-09-10-audits/SCOPED-MCP-RECORD-READ-2026-09-09.md)를 따른다.

제한 검색은 query와 limit(1~50)을 서명에 결합하고 전체 페이지 분류 검사를 통과한 lexical record만 반환한다. 권한 밖 원본의 제목·snippet·corpus 점수는 반환하지 않으며, 허용 결과를 고른 뒤 limit을 적용한다. [검색 인수와 수집 결손](docs/archive/2026-09-10-audits/SCOPED-MCP-SEARCH-2026-09-09.md)을 참고한다.

동일한 어댑터로 여러 원본을 수집할 때는 각 `[[sources]]`에 서로 다른 ID를 지정한다. pipeline이 ID별 인스턴스와 커서를 유지하며, 중복 ID는 거부한다. 명시적으로 선택한 source/adapter ID 중 해석되지 않는 이름이 있으면 `SOURCE_NOT_FOUND`로 실패하며 나머지 원본만 부분 수집하지 않는다. [markdown 다중 원본의 실제 CLI 검증](docs/archive/2026-09-10-audits/MULTI-SOURCE-INGEST-FIX-2026-09-09.md)을 참고한다.

### Scoped V4 요청 실행 설정

`apply-requests --once`에서 scoped V4 요청을 처리하려면 서버의 고정 설정 파일에 검증기 자격증명 경로를 명시한다. 기존 자비스 공개키·provider 서명키 설정도 필요하다.

```toml
[scoped_provider_verifier]
credentials_path = "/home/jm/.config/second-brain/provider-credentials.json"
```

자격증명 파일은 서버 소유의 비공개 canonical JSON이다. `origin`(자비스 HTTPS origin), `cookie_id`, `csrf_token`을 담으며 별도 CA가 필요한 경우 절대 경로의 `ca_file`을 추가한다. 자격증명은 여기서 발급하지 않는다. CA는 최대256KiB의 일반 PEM 파일이어야 한다. 설정 형식·파일 권한·TLS 설정을 요청 원장보다 먼저 검사하고, 실제 처리 중에는 HTTPS를 통해 현재 로그인·정책을 매번 확인한다.

```bash
SB_CONFIG=/home/jm/.config/second-brain/config.toml sb apply-requests --once
```

이 설정은 이미 수락된 scoped 요청의 실행을 연결한다. 공개 MCP scoped 쓰기나 자격증명 공급·회전을 자동 활성화하지 않는다. [CLI 연결과 실제 TLS 검증 범위](docs/archive/2026-09-10-audits/SCOPED-PROVIDER-RUNTIME-2026-09-09.md)를 참고한다.

### Scoped V4 쓰기 MCP 프로필

검증기 설정이 있는 별도 서버 설정으로 쓰기 전용 연결을 시작한다. 이 설정에는 `mcp_scoped_read`를 함께 넣지 않는다.

```bash
SB_CONFIG=/home/jm/.config/second-brain/write-config.toml \
SB_MCP_CONTRACT_PROFILE=scoped-request-write-v1 sb mcp
```

이 프로필은 `sb_write_request(request)` 한 개만 제공한다. 자비스는 같은 `scoped-request-write-v1` 전송 프로필과 고정 계약을 선택한다. 응답은 수락 영수증이며, 처리는 `apply-requests --once`, 완료·수락 응답 유실 확인은 별도 `scoped-record-read-v5` 연결을 사용한다. 오류나 연결 종료만으로 미수락을 단정하고 재전송하지 않는다. [계약과 실제 MCP→HTTPS→CLI 검증](docs/archive/2026-09-10-audits/SCOPED-WRITE-MCP-2026-09-09.md)을 참고한다.

### 최초 세대 이전의 scoped 원장 상태

`SB_MCP_CONTRACT_PROFILE=scoped-request-status-v1`은 기존 `[mcp_scoped_read]`와 신뢰 공개키 설정을 사용하여 `sb_request_status`만 제공한다. 전체 원래 V4 요청과 현재 서명 `read_fence`/`access_claim`이 필요하다. 활성 기억 세대 없이 pending/failed와 원래 수락을 회수하며, 현재 기억 조회나 최종 완료 증거를 제공하지 않는다. 원장 부재는 조회 불가이며 not_found로 대체하지 않는다. 자비스 소비자 연결은 후속 작업이다. [계약·검증 및 제한](docs/archive/2026-09-10-audits/SCOPED-JOURNAL-STATUS-2026-09-09.md).
