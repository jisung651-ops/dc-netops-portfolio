"""로그 문장 틀: 숫자 · IP · MAC · 포트 이름 등을 지운다 (학습 · 실시간 감지 공용)."""
import re

LINE = re.compile(r"^(\d{4}-\d\d-\d\dT[\d:.]+[+-]\d\d:\d\d)\s+(\S+)\s+(.*)$")
MNEM = re.compile(r"%[A-Z0-9_]+-\d-[A-Z0-9_]+")
IPNAME = {"10.255.1.25": "A-EVPN-SP-1", "10.255.1.41": "A-EVPN-LF-1", "10.255.1.42": "A-EVPN-LF-2"}
SKIP = {"MGMT-SRV-B", "EXT-B-FW-1", "EXT-B-FW-2"}  # 서버 로그, 방화벽 연결 기록은 뺌
# 로그인 · 설정 세션 줄 — 일부러 낸 장애를 정답으로 배울 때(12/13) 뺀다 (장애를 API 로 냈다는 흔적이라 반칙)
NOISE = re.compile(r"SEC_LOGIN|LOGOUT|%SYS-5-CONFIG|CONFIG_SESSION|VSHD_SYSLOG_CONFIG|Aaa|accounting|sshd|Configured from|command-api|ConfigAgent")


def split_line(line: str):
    """한 줄 → (시각 문자열, 메시지). 형식이 다르면 None."""
    m = LINE.match(line.rstrip("\n"))
    if not m:
        return None
    rest = m.group(3)
    mm = MNEM.search(rest)
    return m.group(1), (rest[mm.start():] if mm else rest)


def template(s: str) -> str:
    s = re.sub(r"\(message repeated \d+ times\)", "", s)
    s = re.sub(r"\b\d{1,3}(\.\d{1,3}){3}(/\d+)?\b", " IPADDR ", s)
    s = re.sub(r"\b[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}\b|\b([0-9a-f]{2}:){5}[0-9a-f]{2}\b", " MACADDR ", s, flags=re.I)
    s = re.sub(r"\b(Ethernet|Eth|Et|Port-Channel|port-channel|Po|Vlan|Loopback|loopback|nve|Management|mgmt|GigabitEthernet|Gi|Tunnel)\s?\d+(/\d+)*(\.\d+)?\b", " IFNAME ", s)
    s = re.sub(r"\b0x[0-9a-f]+\b", " HEX ", s, flags=re.I)
    s = re.sub(r"ansible_\d+|session \S+_\d+", " SESSION ", s)
    s = re.sub(r"\b\d+\b", " NUM ", s)
    return re.sub(r"\s+", " ", s).strip()
