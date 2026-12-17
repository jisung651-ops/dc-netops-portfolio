# 3. AI 연결 방법 — 구독(Claude Code) · API · MCP

이 프로젝트의 핵심은 도구 서버(netmcp)입니다. AI 엔진은 바꿔 끼울 수 있습니다. 실습에서는 1번(구독)으로 돌렸고, 2번(API)과 3번(MCP 직접 사용)도 같은 netmcp로 됩니다.

## 0. 세 가지 한눈에

| | ① 구독 + Claude Code 헤드리스 (**실습에서 쓴 방식**) | ② Claude API (사용량 과금) | ③ MCP로 대화창에 직접 연결 |
|---|---|---|---|
| 한 줄 | 서버에서 `claude -p`를 프로그램이 부름 | 프로그램이 Anthropic API를 직접 부름 | 사람이 쓰는 Claude 대화창에 netmcp 도구를 붙임 |
| 누가 쓰나 | 캔버스 · 명령줄 진단 (자동) | 캔버스 · 서비스 (자동) | 운영자 · 개발자 (대화) |
| 인증 | 구독 계정 토큰 (`claude setup-token`, 1년) | Claude Console API 키 | 각자 Claude Code · Desktop 로그인 |
| 비용 | 구독료 안 (추가 없음), 대신 5시간 · 7일 한도 | 토큰당 과금 (아래 표), 월 한도 설정 가능 | 구독료 안 |
| 쓸 수 있는 범위 | **본인만 쓰는 도구**까지 (Anthropic 이용 정책) | 남에게 제공하는 서비스도 가능 | 본인 |
| 코드 변경 | 지금 코드 그대로 | `claude -p`에 키만 바꾸거나, SDK로 새로 (아래 2절) | 없음 (등록 명령 한 줄) |
| 실습에서 | 사용 (진단 22번 · 12/11) | 예제 코드만 (키가 없어 실행 안 함, MCP 연결 · 도구 변환까지 확인) | 사용 (맥 VS Code의 Claude Code) |

**고르는 기준:**
- 혼자 실습하거나 시험할 때는 ①을 씁니다.
- 팀이나 회사 운영 도구로 여러 사람에게 제공한다면 ②를 씁니다.
- 사람이 대화하며 장비를 조회하는 용도라면 ③을 씁니다.

---

## 1. 구독 + Claude Code 헤드리스 (지금 방식)

### 원리

Claude Code는 터미널 대화창으로 쓰는 프로그램이지만, `claude -p "질문"`으로 **한 번 묻고 답을 받는 명령**으로도 쓸 수 있습니다. 이를 "헤드리스"라고 합니다. 캔버스 서버는 이 명령을 서브프로세스로 실행하고 출력(stream-json)을 한 줄씩 읽습니다 ([2-2](2_세부_동작_원리/2-2_진단_에이전트.md)).

### 설정 순서 (CENTRAL 서버, ubuntu 계정)

| 순서 | 어디서 | 명령 · 할 일 |
|---|---|---|
| 1 | 서버 | Claude Code 설치: `curl -fsSL https://claude.ai/install.sh \| bash` → `~/.local/bin/claude` |
| 2 | **브라우저가 있는 PC** (맥 등) | `claude setup-token` → 브라우저에서 구독 계정으로 로그인 · 승인 → 터미널에 `sk-ant-oat…` 토큰이 출력됨 (1년 유효) |
| 3 | 서버 | 토큰을 화면에 안 보이게 입력받아 저장: `~/.config/agentops/claude.env` (권한 600)에 `CLAUDE_CODE_OAUTH_TOKEN=<토큰>` (실습에서는 `save_claude_token.sh`로 입력 · 저장 · 시험 호출까지 한 번에) |
| 4 | 서버 | 시험: `CLAUDE_CODE_OAUTH_TOKEN=… claude -p "한 단어로만 답해: 연결됨" --output-format json` → `"result": "연결됨"` |

### 주의

| 항목 | 내용 |
|---|---|
| 토큰은 채팅 · git에 넣지 않음 | 서버 파일에만. 캔버스는 실행할 때마다 이 파일을 다시 읽어서, 토큰을 바꿔도 재시작이 필요 없음 |
| `ANTHROPIC_API_KEY`가 있으면 그쪽이 먼저 | 서버 환경에 API 키가 있으면 구독 대신 API로 과금됨 → 캔버스는 실행 때 이 변수를 지움 |
| 계정이 바뀌면 | 새 계정으로 2~3번만 다시. 진단 기록 · 설정은 그대로 |
| 한도 | 사람이 Claude를 쓰는 것과 같은 한도에서 깎임. Pro 기준 진단 1번에 5시간 한도 약 1~3%p (12/11 측정) |
| 사용 범위 | 구독은 **본인 개인 도구**까지입니다. 여러 사람이 쓰는 서비스로 운영하려면 ②로 바꿔야 함 |

---

## 2. Claude API (사용량 과금)

### 준비

| 순서 | 내용 |
|---|---|
| 1 | **Claude Console**(platform.claude.com) 가입. claude.ai 구독과는 별개 계정 · 별개 결제 (Pro 구독에는 API 크레딧이 포함되지 않음) |
| 2 | Billing에서 선불 크레딧 충전 + **월 사용 한도** 설정 (예: 20달러) |
| 3 | 인증: **본인 PC**에서는 Anthropic CLI로 브라우저 로그인 `ant auth login` (키 파일을 만들지 않아도 됨, 맥은 `brew install anthropics/tap/ant`). **서버**처럼 사람이 없는 곳은 API 키 (`sk-ant-api…`, Console의 Settings → API keys)를 서버 비밀 파일에 |
| 4 | 모델 고르기 (아래 요금) |

### 요금 (100만 토큰당, 2026-12 공식 자료 기준)

| 모델 | 입력 | 출력 | 캐시 읽기 | 이 프로젝트에서 |
|---|---|---|---|---|
| Claude Opus 5.5 | $4 | $20 | $0.20 | 원인 보고서 품질 최고 |
| Claude Sonnet 5.5 | $2 | $10 | $0.10 | 평소 기본 |
| Claude Haiku 5.5 | $0.10 | $0.50 | — | 대량 1차 분류 (프롬프트 10만 토큰 이하 기준) |

**어림 비용:** 아래 값은 캔버스가 구독 실행 때 함께 기록한 "API였다면 얼마"(`claude -p`의 `total_cost_usd`)로 본 것입니다.

| 기준 | Haiku | Sonnet | Opus |
|---|---|---|---|
| 첫 진단 1번 | 0.01달러 | 0.07~0.21달러 | 0.29달러 |
| 진단 한 건 (질문 · 검증까지) | 0.01달러 | 0.11~1.16달러 | 1.18달러 |
| 12/11 하루 전체 (22번 실행) | 4.67달러 | | |

입력의 대부분이 캐시 읽기라서(같은 시스템 프롬프트 · 도구 설명) 생각보다 쌉니다.

### 방법 A — 지금 코드에서 키만 바꾸기 (가장 쉬움)

`claude -p`는 API 키로도 돕니다. 캔버스 서버에서 두 줄만 바꾸면 됩니다.

| 파일 · 함수 | 지금 (구독) | API로 |
|---|---|---|
| `~/.config/agentops/claude.env` | `CLAUDE_CODE_OAUTH_TOKEN=…` | `ANTHROPIC_API_KEY=sk-ant-api…` |
| `server.py` `claude_turn()` | `env.pop("ANTHROPIC_API_KEY")` 후 OAuth 토큰을 넣음 | 이 부분을 바꿔 `ANTHROPIC_API_KEY`를 넣음 |
| `agent/diagnose.sh` | `unset ANTHROPIC_API_KEY` | 이 줄을 지움 |

나머지(netmcp, 프롬프트, 화면, 승인 흐름)는 그대로입니다. 비용은 Console에서 확인합니다.

### 방법 B — 공식 SDK로 직접 (Claude Code 없이)

Anthropic 파이썬 SDK에는 **MCP 도구를 API 도구로 바꿔 주는 도우미**(`async_mcp_tool`)와, "도구 호출 → 결과 전달 → 다시 생각"을 대신 반복해 주는 **tool runner**가 있습니다. 그래서 netmcp를 고치지 않고 그대로 씁니다.

예제: [`6_코드/예제/api_diagnose.py`](6_코드/예제/api_diagnose.py) (70줄)

```python
from anthropic import AsyncAnthropic
from anthropic.lib.tools.mcp import async_mcp_tool
from mcp import ClientSession
from mcp.client.stdio import stdio_client, StdioServerParameters

client = AsyncAnthropic()                        # ANTHROPIC_API_KEY 를 읽음
async with stdio_client(NETMCP) as (read, write):    # netmcp 를 claude -p 때와 똑같이 띄움
    async with ClientSession(read, write) as mcp_client:
        await mcp_client.initialize()
        tools = (await mcp_client.list_tools()).tools        # 도구 14개
        runner = client.beta.messages.tool_runner(
            model="claude-opus-5-5", max_tokens=16000, thinking={"type": "adaptive"},
            system=open("agent/system_prompt.md").read(),
            messages=[{"role": "user", "content": "B-LF-1 BGP 이웃 상태 알려줘"}],
            tools=[async_mcp_tool(t, mcp_client) for t in tools],
        )
        async for message in runner:                 # 도구를 부를 때마다 한 턴씩
            ...
```

| 항목 | 내용 |
|---|---|
| 설치 | `pip install "anthropic[mcp]"` (파이썬 3.10 이상) |
| 실행 | `ANTHROPIC_API_KEY=… python api_diagnose.py "증상"` |
| 확인한 것 | 맥에서 SDK 2.20.0 설치 → ssh로 netmcp 연결 → 도구 14개 목록 → API 도구 14개로 변환 → `zabbix_problems` 호출까지 정상 |
| 확인 못 한 것 | 실제 API 호출 (실습 중 API 키 없음) |
| 캔버스에 붙이려면 | `claude_turn()`의 subprocess 부분을 이 루프로 바꾸고, 메시지의 `tool_use` · `tool_result` · `text`를 지금처럼 화면 이벤트로 바꿈. 이어서 대화는 `messages` 목록을 진단 기록에 저장해 다음 요청에 이어 붙임 |

**A와 B 중에는** 빨리 바꾸려면 A를 씁니다. Claude Code를 서버에 두고 싶지 않거나, 요청을 세밀하게 다루고 싶으면(프롬프트 캐시, 스트리밍, 비용 상한) B가 맞습니다.

---

## 3. MCP로 대화창에 직접 연결 (사람이 쓰기)

캔버스 없이, 평소 쓰는 Claude 대화창에서 장비를 조회합니다. netmcp가 MCP 서버라서 등록만 하면 됩니다.

### 맥의 Claude Code (VS Code 확장 · 터미널) — 실습에서 한 것

| 순서 | 할 일 |
|---|---|
| 1 | 맥 ssh 공개키를 CENTRAL `ubuntu` 계정에 등록 (`ssh-copy-id ubuntu@10.99.34.111`) → 암호 없이 접속되는지 확인 |
| 2 | 저장소 폴더에서 등록 (아래 명령). `--scope local` = 이 폴더에서만 보임 |
| 3 | Claude Code를 다시 열고 `/mcp`로 netmcp 연결 확인 → 대화에서 "B-LF-1 BGP 요약 보여 줘"처럼 질문 |

```bash
claude mcp add --scope local netmcp -- \
  ssh -T -o BatchMode=yes -o LogLevel=ERROR -o ServerAliveInterval=30 ubuntu@10.99.34.111 \
  env AGENTOPS_HOME=/opt/agentops PYTHONPATH=/opt/agentops/netmcp \
      NETMCP_RUN_LOG=/opt/agentops/runs/mac_claude_code.tools.jsonl \
  /opt/agentops/venv/bin/python /opt/agentops/netmcp/netmcp.py
```

- **원리:** Claude Code가 이 ssh 명령을 실행하면 서버에서 netmcp가 뜹니다. ssh의 표준 입출력이 그대로 MCP 통로가 됩니다. 장비 계정은 서버 파일에만 있고 맥에는 없습니다.
- **같은 안전장치:** 허용 목록 · 읽기 전용 계정 · 비밀 가림이 모두 netmcp 안에 있으므로, 캔버스와 똑같이 적용됩니다. 조치안 도구도 보이지만, 캔버스 서버가 없으면 실행 버튼이 없어 제안으로만 남습니다.
- **해제:** `claude mcp remove netmcp -s local`
- **기록:** 맥에서 부른 도구는 서버 `runs/mac_claude_code.tools.jsonl`에 남습니다 ([진단기록](5_시연자료/진단기록/mac_claude_code.tools.jsonl), 7건).
- **헤드리스로 시험할 때:** VS Code 확장 환경에서는 MCP 연결을 기다리지 않고 답부터 할 수 있습니다. `MCP_CONNECTION_NONBLOCKING=false claude -p "…"`처럼 연결을 기다리게 합니다.

![맥 Claude Code에서 netmcp 도구로 조회](5_시연자료/사진/10_맥_ClaudeCode_netmcp.png)

### 다른 MCP 클라이언트

| 클라이언트 | 등록 위치 | 값 |
|---|---|---|
| Claude Desktop | 설정 → 개발자 → 설정 파일 편집 (`claude_desktop_config.json`) | `"mcpServers": {"netmcp": {"command": "ssh", "args": [위 ssh 명령의 인자들]}}` |
| 서버 안의 Claude Code | `agent/mcp.json` (지금 캔버스가 쓰는 것) | ssh 없이 `venv/bin/python netmcp.py` 직접 |
| 직접 만든 프로그램 | MCP 파이썬 SDK `stdio_client` | 위 2절 방법 B와 같음 |

### MCP 서버를 새로 만들 때 (netmcp를 예로)

| 요소 | netmcp에서 |
|---|---|
| 라이브러리 | MCP 파이썬 SDK (`mcp` 2.3) — `MCPServer` + `@server.tool()` |
| 도구 이름 · 인자 | 파이썬 함수 이름 · 타입 힌트가 그대로 도구 스키마가 됨 |
| 도구 설명 | 함수 docstring = AI가 읽는 사용 설명서. **여기에 요령을 적을수록 AI가 덜 헤맴** (장비별 문법 차이, 언제 쓰는지) |
| 결과 | 글(문자열). 표는 JSON으로 돌려줘도 AI가 잘 읽음 |
| 오류 | 예외 대신 "[도구 오류] 이유" 글로 → AI가 고쳐서 다시 시도 |
| 실행 | `server.run("stdio")` |

---

## 4. 처음에 검토했던 다른 선택지

| 방법 | 판단 | 이유 |
|---|---|---|
| 로컬 LLM (Ollama 등) | 안 씀 | 맥(8GB)에서는 3~4B급 작은 모델만 돌아, 도구를 여러 번 이어 부르는 진단이 자주 엉뚱해짐. 서버에는 GPU가 없음 |
| 다른 회사 API 무료 등급 | 안 씀 | 무료 등급은 입력을 학습에 쓸 수 있다는 조건이 흔함 → 장비 설정이 넘어감 |
| 작은 모델을 직접 학습 | 보류 | 학습 데이터(진단 기록)가 9건뿐. 지금 구조(도구 + 프롬프트)로 범용 모델이 충분히 동작함 |
| Anthropic Managed Agents (에이전트를 Anthropic이 대신 실행) | 안 씀 | 우리 관리망(10.255.x)에 닿지 않고, 승인 단계를 우리 서버가 쥐어야 함 |
