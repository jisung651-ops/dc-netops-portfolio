#!/bin/bash
# 진단 1회 실행 (1단계: 명령줄). 사용: diagnose.sh "증상 설명" [모델]
# 결과: runs/<시각>.json (claude 최종 응답) + runs/<시각>.tools.jsonl (도구 호출 기록 = 재생 원본)
set -euo pipefail
H=/opt/agentops
Q="${1:?증상 설명을 넣으세요}"
MODEL="${2:-}"
ID=$(date +%Y%m%d_%H%M%S)
mkdir -p "$H/runs"
set -a; . ~/.config/agentops/claude.env; set +a
unset ANTHROPIC_API_KEY
export NETMCP_RUN_LOG="$H/runs/$ID.tools.jsonl" AGENTOPS_HOME="$H"
cd "$H"
args=(-p "$Q" --system-prompt "$(cat "$H/agent/system_prompt.md")"
      --tools "" --mcp-config "$H/agent/mcp.json" --strict-mcp-config
      --allowedTools "mcp__netmcp" --output-format json)
[ -n "$MODEL" ] && args+=(--model "$MODEL")
~/.local/bin/claude "${args[@]}" > "$H/runs/$ID.json"
"$H/venv/bin/python" - "$H/runs/$ID.json" "$NETMCP_RUN_LOG" <<'EOF'
import json, sys
d = json.load(open(sys.argv[1]))
try:
    tools = [json.loads(l) for l in open(sys.argv[2])]
except FileNotFoundError:
    tools = []
print(d.get("result", ""))
u = d.get("usage", {})
print("\n---")
print(f"도구 호출 {len(tools)}번:", ", ".join(f"{t['tool']}({t['args'].get('device', '')} {t['args'].get('command', '')})".replace("( )", "") for t in tools))
print(f"모델 {list((d.get('modelUsage') or {}).keys())} | 턴 {d.get('num_turns')} | {round(d.get('duration_ms', 0) / 1000)}초 | "
      f"토큰 입력 {u.get('input_tokens')} 캐시읽기 {u.get('cache_read_input_tokens')} 캐시쓰기 {u.get('cache_creation_input_tokens')} 출력 {u.get('output_tokens')}")
print("오류:", d.get("is_error"))
EOF
