"""Claude API(사용량 과금)로 진단 1회 — netmcp 도구를 그대로 쓴다.

구독 방식(claude -p) 대신 Anthropic 공식 파이썬 SDK 로 같은 일을 하는 예제.
netmcp 는 고치지 않는다. SDK 의 MCP 변환 도우미(async_mcp_tool)가 MCP 도구를 API 도구로 바꿔 준다.

준비 (CENTRAL, /opt/agentops/venv):
    /opt/agentops/venv/bin/pip install "anthropic[mcp]"
    export ANTHROPIC_API_KEY=sk-ant-api…      # Claude Console(platform.claude.com) 에서 발급한 키
실행:
    /opt/agentops/venv/bin/python api_diagnose.py "B-LF-1 BGP 이웃 상태 알려줘"

※ 이 예제는 공식 SDK 문서 형식대로 썼지만, 실습 중에는 API 키가 없어 실제로 돌려 보지 못했다.
"""
import asyncio
import os
import sys
from pathlib import Path

from anthropic import AsyncAnthropic
from anthropic.lib.tools.mcp import async_mcp_tool
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

H = Path(os.environ.get("AGENTOPS_HOME", "/opt/agentops"))
MODEL = os.environ.get("AGENT_MODEL", "claude-opus-5-5")     # 값이 싼 쪽: claude-sonnet-5-5 · claude-haiku-5-5

# netmcp 를 claude -p 때와 똑같이 stdio 로 띄운다 (mcp.json 과 같은 값)
NETMCP = StdioServerParameters(
    command=str(H / "venv/bin/python"),
    args=[str(H / "netmcp/netmcp.py")],
    env={**os.environ, "AGENTOPS_HOME": str(H), "PYTHONPATH": str(H / "netmcp"),
         "NETMCP_RUN_LOG": str(H / "runs/api_example.tools.jsonl")},
)


async def main(question: str) -> None:
    client = AsyncAnthropic()      # ANTHROPIC_API_KEY 를 환경 변수에서 읽음
    system = (H / "agent/system_prompt.md").read_text()
    async with stdio_client(NETMCP) as (read, write):
        async with ClientSession(read, write) as mcp_client:
            await mcp_client.initialize()
            tools = (await mcp_client.list_tools()).tools
            print(f"netmcp 도구 {len(tools)}개:", ", ".join(t.name for t in tools))

            # tool_runner 가 "도구 호출 → 결과 전달 → 다시 생각" 반복을 대신 돌린다
            runner = client.beta.messages.tool_runner(
                model=MODEL,
                max_tokens=16000,
                thinking={"type": "adaptive"},
                system=system,
                messages=[{"role": "user", "content": question}],
                tools=[async_mcp_tool(t, mcp_client) for t in tools],
            )
            async for message in runner:
                for block in message.content:
                    if block.type == "tool_use":
                        print(f"[도구] {block.name} {block.input}")
                    elif block.type == "text":
                        print(block.text)
                u = message.usage
                print(f"  (입력 {u.input_tokens} · 출력 {u.output_tokens} 토큰)")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "지금 Zabbix 장애가 있는지 확인하고, 있으면 원인을 진단해 줘"))
