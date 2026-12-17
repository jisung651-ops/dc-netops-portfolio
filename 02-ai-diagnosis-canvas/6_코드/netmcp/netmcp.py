"""netmcp — 네트워크 진단 도구 MCP 서버 (B안: 전부 읽기 전용).

claude -p 가 stdio 로 띄운다. 비밀(장비·Zabbix 암호)은 환경 변수로만 받는다.
"""
import json

from mcp.server.mcpserver import MCPServer

import netlib as nl

server = MCPServer(
    name="netmcp",
    instructions=(
        "대한CC 데이터센터 패브릭(Site A·Site B, VXLAN EVPN, EVPN Multi-Site) 진단용 읽기 전용 도구. "
        "장비 이름은 inventory 로, 연결은 topology 로 먼저 확인한다. device_show 는 허용된 show 명령만 된다."
    ),
)


def _run(tool, args, fn):
    try:
        result = fn()
    except Exception as e:  # 도구 오류는 에이전트가 읽고 다른 길을 찾게 문장으로 돌려준다
        result = f"[도구 오류] {e}"
    nl.record(tool, args, result)
    return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=1)


@server.tool()
def inventory(site: str = "", role: str = "") -> str:
    """관제 대상 장비 목록 (이름·사이트·역할·플랫폼·관리 IP). site: A|B, role: spine|leaf|bgw|border. 빈 값이면 전체."""
    return _run("inventory", {"site": site, "role": role}, lambda: nl.inventory(site, role))


@server.tool()
def topology(device: str = "") -> str:
    """물리 링크 목록 (a·a_port ↔ b·b_port, kind: underlay|peer|dci|ext|mgmt). device 를 주면 그 장비의 링크만."""
    return _run("topology", {"device": device}, lambda: nl.topology(device))


@server.tool()
def device_show(device: str, command: str) -> str:
    """장비에 show 명령 하나를 실행해 텍스트 출력을 돌려준다 (Nexus NX-API · Arista eAPI, 읽기 전용 계정).
    허용: show bgp/ip bgp/ip route/nve/vxlan/evpn/l2route/interface/lldp/vpc/mlag/vlan/mac address-table/logging last 등.
    running-config·tech-support·파이프(|)는 안 된다. Arista 는 'show bgp evpn summary', Nexus 는 'show bgp l2vpn evpn summary' 처럼 문법이 다르다.
    IOS(DCI-R1·R2, MGMT-R-*)도 된다 — 예: 'show interfaces GigabitEthernet1' (MTU 포함), 'show ip ospf neighbor'."""
    return _run("device_show", {"device": device, "command": command}, lambda: nl.device_show(device, command))


@server.tool()
def device_ping(device: str, target: str, size: int = 0, df_bit: bool = False, source: str = "",
                vrf: str = "default", count: int = 3) -> str:
    """장비에서 ping (명령은 도구가 만든다). MTU 확인은 size(예: 8972·1472) + df_bit=True.
    VTEP 사이는 source 에 루프백(예: loopback0 / Loopback0), 테넌트는 vrf 이름. count 최대 5."""
    a = {"device": device, "target": target, "size": size, "df_bit": df_bit, "source": source, "vrf": vrf, "count": count}
    return _run("device_ping", a, lambda: nl.device_ping(**a))


@server.tool()
def ip_owner(ip: str) -> str:
    """IP 주소가 어느 장비·인터페이스·VRF 것인지 (보조 IP·vPC 공용 VTEP·Multi-Site VIP 포함). 표는 하루마다 새로 만든다."""
    return _run("ip_owner", {"ip": ip}, lambda: nl.ip_owner(ip))


@server.tool()
def ipmap_refresh() -> str:
    """IP→장비 표를 지금 새로 만든다 (장비 25대 조회, 20초 안팎). 장비 구성이 바뀐 뒤에만."""
    return _run("ipmap_refresh", {}, nl.ipmap_refresh)


@server.tool()
def zabbix_problems(min_severity: int = 2, host: str = "") -> str:
    """Zabbix 의 현재 장애 목록 (최신순 50개). min_severity: 0~5 (2=경고 이상). host 를 주면 그 장비만."""
    return _run("zabbix_problems", {"min_severity": min_severity, "host": host},
                lambda: nl.zabbix_problems(min_severity, host))


@server.tool()
def zabbix_items(host: str, search: str) -> str:
    """Zabbix 항목 검색 (이름에 search 포함, * 와일드카드 가능) → itemid·마지막 값. 예: search='*NVE*', '*BGP*', '*Ethernet1/3*'."""
    return _run("zabbix_items", {"host": host, "search": search}, lambda: nl.zabbix_items(host, search))


@server.tool()
def zabbix_history(itemid: str, hours: float = 1.0) -> str:
    """항목 하나의 최근 값 이력 (최신순, 최대 60개). 장애 전후 변화를 볼 때."""
    return _run("zabbix_history", {"itemid": itemid, "hours": hours}, lambda: nl.zabbix_history(itemid, hours))


CARD_KINDS = {"summary", "evidence", "hypothesis", "chart", "topology", "next", "verify", "note"}


@server.tool()
def canvas_card(kind: str, title: str, body: str = "", status: str = "", devices: list[str] | None = None,
                links: list[str] | None = None, itemid: str = "", hours: float = 2.0) -> str:
    """운영자 화면(캔버스)에 카드 한 장을 올린다. 진단 중 중요한 순간마다 부른다 (한 진단에 3~6장).
    kind: summary(지금 판단 — status 필수: 확인 중|원인 추정|확정|정상) · evidence(근거: 명령과 핵심 출력 몇 줄) ·
          hypothesis(원인 후보·배제한 후보 표) · chart(Zabbix 항목 추이 — itemid·hours, 그래프는 화면이 그린다) ·
          topology(관련 장비·링크 강조 — devices 장비 이름 목록, links 'A-BGW-1:DCI-R1' 형식) ·
          next(사람이 확인할 것) · verify(조치 뒤 검증 결과) · note(기타).
    body 는 마크다운 (짧은 문장·표). 같은 kind 의 summary 를 다시 올리면 화면의 판단이 갱신된다."""
    if kind not in CARD_KINDS:
        return f"[도구 오류] kind 는 {', '.join(sorted(CARD_KINDS))} 중 하나"
    if kind == "summary" and status not in ("확인 중", "원인 추정", "확정", "정상"):
        return "[도구 오류] summary 는 status 가 필요: 확인 중|원인 추정|확정|정상"
    if kind == "chart" and not itemid:
        return "[도구 오류] chart 는 itemid 가 필요 (zabbix_items 로 찾기)"
    a = {"kind": kind, "title": title, "status": status, "devices": devices or [], "links": links or [],
         "itemid": itemid, "hours": hours, "body": body[:3000]}
    nl.record("canvas_card", a, "ok")
    return "카드를 올렸다."


@server.tool()
def mfo_drift() -> str:
    """MFO 정책 대비 장비 설정 어긋남 (마지막 점검 결과, 장비 백업 기준). 테넌트 VLAN·VRF·기준선(관리·DCI 설정) 누락을 찾을 때."""
    return _run("mfo_drift", {}, nl.mfo_drift)


@server.tool()
def mfo_policy(tenant: str = "") -> str:
    """MFO 테넌트 정책 (테넌트·VLAN·VNI·사이트) 과 정책 버전 이력. tenant 를 주면 그 테넌트 전체 정의."""
    return _run("mfo_policy", {"tenant": tenant}, lambda: nl.mfo_policy(tenant))


@server.tool()
def mfo_preview(device: str = "") -> str:
    """정책대로 배포하면 장비마다 새로 들어갈 줄 (최신 백업과 비교, 장비에 접속하지 않음). device 를 주면 그 장비만."""
    return _run("mfo_preview", {"device": device}, lambda: nl.mfo_preview(device))


@server.tool()
def propose_action(action: str, title: str, reason: str, target_commit: str = "", sites: list[str] | None = None,
                   device: str = "", interface: str = "", neighbor: str = "") -> str:
    """조치안을 캔버스에 올린다 (실행 안 함 — 사람이 승인 버튼을 눌러야 실행).
    MFO 조치: deploy(정책대로 빠진 테넌트 설정 넣기) · restore(정책을 target_commit 버전으로 원복) · read(장비 설정 다시 읽고 점검 새로). sites: ['A'] · ['B'] (비우면 둘 다).
    정해진 장비 조치 (사람이 내린 것을 다시 켜는 것만):
      if_enable — device·interface. 관리자가 shutdown 한 패브릭 링크(underlay·peer·dci) 또는 Vxlan1/nve1 다시 켜기.
      bgp_neighbor_enable — device·neighbor(IP). 관리자가 shutdown 한 BGP 이웃 다시 켜기.
      도구가 지금 상태를 확인해서, 관리자가 내린 상태가 아니면 거절한다 (물리 장애는 대상 아님).
      config_revert — device·interface. 사건 직전에 바뀐 패브릭 링크 인터페이스 설정(MTU · OSPF 타이머 등)을 '변경 전 백업'대로 되돌리기.
      사건 정보의 '변경 전 백업 → 지금' 차이에 그 인터페이스 줄이 보이고, 그 변경이 원인이라고 장비 출력으로 확인했을 때만.
    그 밖의 설정 변경은 권장 조치 글로만 쓴다. title: 한 줄 이름, reason: 왜 이 조치인지 (근거 포함)."""
    a = {"action": action, "title": title, "reason": reason, "target_commit": target_commit, "sites": sites or [],
         "device": device, "interface": interface, "neighbor": neighbor}
    return _run("propose_action", a, lambda: nl.propose_action(**a))


@server.tool()
def data_health(host: str = "") -> str:
    """Zabbix 수집 데이터 품질 점검 결과 (15분마다): 값이 안 들어오는 항목 · 미지원 항목 · 0 에 멈춘 카운터 · 링크 속도보다 큰 말이 안 되는 값.
    Zabbix 수치를 근거로 쓰기 전에 그 장비(host)를 한 번 확인한다. 여기 나온 항목은 장비 출력으로 다시 확인한다."""
    return _run("data_health", {"host": host}, lambda: nl.data_health(host))


if __name__ == "__main__":
    server.run("stdio")
