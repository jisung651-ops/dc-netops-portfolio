#!/usr/bin/env python3
"""담당자별 관리망(Day-0) 설정 생성 — 장비 목록에서 자동으로 만들어 오타를 막음.

사용:  /opt/homebrew/opt/ansible/libexec/bin/python mgmt/day0/gen.py
결과:  mgmt/day0/out/<담당>/<장비>.cfg   (콘솔 붙여 넣기용, ASCII 만)
       docs/Day0_<담당>.md               (담당자별 안내 문서)
       docs/관리망_Day0_설정_전달.md    (요약 안내)
값 출처: mfo/inventory/devices.yml(패브릭), mgmt/zabbix/hosts_extra.yml(DCI·EXT), CLAUDE.md 공통 값
"""
import ipaddress
import os
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", ".."))
PW, COMM = "CHANGE_ME", "CHANGE_ME_SNMP"
CENTRAL = "10.255.0.10"
ZONE = {"A": ("10.255.1.0/24", "10.255.1.1", "10.255.1.10"),
        "B": ("10.255.2.0/24", "10.255.2.1", "10.255.2.10"),
        "NOC": ("10.255.0.0/24", "10.255.0.1", CENTRAL)}

FIRST = {
    "nxos": "첫 부팅(콘솔): `Abort Power On Auto Provisioning?` → **yes**, `enforce secure password standard?` → **no**, admin 암호 **CHANGE_ME** 입력, 나머지 설정 마법사는 **no**. 그 뒤 아래 설정을 붙여 넣기",
    "eos":  "첫 부팅(콘솔): `admin` (암호 없음) 로그인 → `zerotouch cancel` (재부팅) → 다시 로그인 후 아래 설정. EOS 4.30 미만이면 `service routing protocols model multi-agent` 넣고 재부팅",
    "ios":  "관리 포트(예시 `Ethernet0/3`)는 PNET에서 관리 Cloud에 연결한 포트로 바꿔서 넣기. 관리 VRF `MGMT`에 넣음",
    "asa":  "관리 포트 `Management0/0`을 PNET 관리 Cloud(MGMT-B)에 연결 (**FW-1·FW-2 둘 다**). **페일오버 쌍**: 관리 설정은 Primary(FW-1)에만 넣고 `standby` 주소를 같이 줌 → Secondary(FW-2)로 자동 복제. FW-2에는 페일오버 링크 설정만. 페일오버 뒤에는 `.75` = 지금 활성 장비, `.76` = 지금 대기 장비 (11/30)",
}

OWNER = {
    "SiteA":    ("Site A 구축 담당", "A",   "MGMT-SW-A (ESXi 포트 그룹 MGMT-A)"),
    "SiteB":    ("Site B 구축 담당", "B",   "MGMT-SW-B (ESXi 포트 그룹 MGMT-B)"),
    "DCI":      ("DCI 담당",         "NOC", "MGMT-SW-NOC (ESXi 포트 그룹 MGMT-NOC)"),
    "EXTERNAL": ("EXTERNAL 담당",    "B",   "MGMT-SW-B (ESXi 포트 그룹 MGMT-B)"),
}


def load(p):
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


def nxos(d, z):
    net, gw, _ = ZONE[z]
    return f"""! {d['name']} - Day-0 (Nexus) mgmt0 -> {net}
configure terminal
hostname {d['name']}
username admin password {PW} role network-admin
vrf context management
  ip route 0.0.0.0/0 {gw}
interface mgmt0
  vrf member management
  ip address {d['mgmt_ip']}/24
  no shutdown
end
copy running-config startup-config
"""


def eos(d, z):
    net, gw, _ = ZONE[z]
    return f"""! {d['name']} - Day-0 (Arista) Management1 -> {net}
enable
configure
hostname {d['name']}
username admin privilege 15 role network-admin secret {PW}
vrf instance MGMT
interface Management1
   vrf MGMT
   ip address {d['mgmt_ip']}/24
   no shutdown
ip route vrf MGMT 0.0.0.0/0 {gw}
management ssh
   vrf MGMT
      no shutdown
end
write memory
"""


def ios(h, z, mgmt_if):
    net, gw, srv = ZONE[z]
    hosts = [srv] if srv == CENTRAL else [srv, CENTRAL]
    lines = [f"! {h['name']} - management ({'CSR1000v IOS-XE' if mgmt_if.startswith('Gigabit') else 'IOS/IOL'}) {mgmt_if} -> {net}, VRF MGMT",
             "configure terminal",
             f"hostname {h['name']}",
             f"username admin privilege 15 secret {PW}",
             f"enable secret {PW}",
             "ip domain name team3.lab",
             "crypto key generate rsa modulus 2048",
             "ip ssh version 2",
             "vrf definition MGMT",
             " address-family ipv4",
             " exit-address-family",
             f"interface {mgmt_if}",
             " description MGMT",
             *([" no switchport"] if "-SW-" in h["name"] else []),
             " vrf forwarding MGMT",
             f" ip address {h['ip']} 255.255.255.0",
             " no shutdown",
             f"ip route vrf MGMT 0.0.0.0 0.0.0.0 {gw}",
             "ip access-list standard ACL-MGMT",
             " permit 10.255.0.0 0.0.255.255",
             "line vty 0 4",
             " access-class ACL-MGMT in vrf-also",
             " login local",
             " transport input ssh",
             "ip access-list standard ACL-SNMP"]
    lines += [f" permit {x}" for x in hosts]
    lines += [f"snmp-server community {COMM} RO ACL-SNMP",
              f"snmp-server host {srv} vrf MGMT version 2c {COMM}",
              "snmp-server enable traps snmp linkdown linkup"]
    lines += [f"logging host {x} vrf MGMT" for x in hosts]
    lines += [f"logging source-interface {mgmt_if} vrf MGMT",
              "logging trap informational",
              f"ntp server vrf MGMT {gw}",
              "clock timezone KST 9 0",
              "end", "write memory", ""]
    return "\n".join(lines)


def asa(h, z):
    net, gw, srv = ZONE[z]
    if h.get("failover") == "secondary":
        # 11/30 ASA failover pair: secondary gets everything from primary by config sync
        return f"""! {h['name']} - ASA failover SECONDARY: do NOT enter management config here
! Management0/0 IP {h['ip']} is the primary's 'standby' address and is replicated automatically.
! Enter only the failover bootstrap (failover lan unit secondary / failover lan interface /
! failover interface ip / failover key / failover) - owned by EXTERNAL.
! Connect Management0/0 to the PNET management cloud (MGMT-B) the same as the primary.
! Check: show failover  ->  'This host: Secondary - Standby Ready'
"""
    standby = f" standby {h['standby_ip']}" if h.get("standby_ip") else ""
    head = (f"! {h['name']} - management (ASA) Management0/0 -> {net}\n"
            + (f"! ASA failover PRIMARY: this config is replicated to the secondary. {h['ip']} = active unit, {h['standby_ip']} = standby unit\n"
               if standby else ""))
    return head + f"""configure terminal
hostname {h['name']}
username admin password {PW} privilege 15
enable password {PW}
interface Management0/0
 management-only
 nameif mgmt
 security-level 100
 ip address {h['ip']} 255.255.255.0{standby}
 no shutdown
route mgmt 10.255.0.0 255.255.0.0 {gw}
aaa authentication ssh console LOCAL
crypto key generate rsa modulus 2048
ssh 10.255.0.0 255.255.0.0 mgmt
ssh version 2
snmp-server host mgmt {srv} community {COMM} version 2c
snmp-server community {COMM}
snmp-server enable traps snmp linkdown linkup
logging enable
logging trap informational
logging host mgmt {srv}
logging host mgmt {CENTRAL}
ntp server {gw} source mgmt
clock timezone KST 9
write memory
"""


def collect():
    devs = load(os.path.join(ROOT, "mfo", "inventory", "devices.yml"))["devices"]
    extra = load(os.path.join(ROOT, "mgmt", "zabbix", "hosts_extra.yml"))["hosts"]
    owners = {"SiteA": [], "SiteB": [], "DCI": [], "EXTERNAL": []}
    for d in devs:
        cfg = nxos(d, d["site"]) if d["platform"] == "nxos" else eos(d, d["site"])
        owners["Site" + d["site"]].append((d["name"], d["platform"], d["mgmt_ip"], cfg))
    for h in extra:
        if h["group"] == "DCI":
            owners["DCI"].append((h["name"], "ios", h["ip"], ios(h, h["zone"], "GigabitEthernet4")))  # 11/30 CSR1000v 로 교체, 관리 = Gi4
        elif h["group"] == "외부망":
            if "-FW-" in h["name"]:
                owners["EXTERNAL"].append((h["name"], "asa", h["ip"], asa(h, h["zone"])))
            else:
                owners["EXTERNAL"].append((h["name"], "ios", h["ip"], ios(h, h["zone"], "Ethernet0/3")))
    out = os.path.join(HERE, "out")
    for o, items in owners.items():
        d = os.path.join(out, o)
        os.makedirs(d, exist_ok=True)
        for name, _, _, cfg in items:
            assert cfg.isascii(), name
            with open(os.path.join(d, f"{name}.cfg"), "w") as f:
                f.write(cfg)
    return owners


def doc_one(key, items):
    """담당별 md 1개 생성 (공통 값 + 자기 장비 표 + 설정 전문)"""
    who, zone, cloud = OWNER[key]
    note = ("> Nexus·Arista가 아닌 장비(DCI·EXTERNAL)는 MFO 대상이 아니라서 "
            "SNMP·syslog·NTP까지 여기 설정에 들어 있습니다.") if key in ("DCI", "EXTERNAL") else ""
    L = [f"# 관리망 Day-0 설정 — {who}", ""]
    L.append(f"> **대상 {len(items)}대.** 각 장비에 **관리 접속 경로만** 넣는 설정입니다. 그 뒤 MFO가 SSH로 접속해 나머지(계정 mfo·zabbix, API, SNMP, syslog, NTP)를 자동으로 넣습니다.")
    if note:
        L.append(note)
    if key == "SiteA":
        L += ["", "> **11/30 오후 변경 (IP 배정표, Site A 담당)**: A-BL-1·2 → **A-OLD-LF-1·2** (관리 IP .51/.52 그대로), "
              "**A-BVTEP-1·2** 추가 (.53/.54), **A-BGW-2** 실제 구성 (.62). 실습 Site A는 PNET 노드 12대 기준. "
              "이미 관리 IP가 들어간 장비(옛 A-BL-1·2)는 `hostname`만 새 이름으로 바꾸면 됩니다."]
    L += ["", "## 공통 값", "",
          "| 항목 | 값 |",
          "|---|---|",
          f"| 계정 | `admin` / `{PW}` (모든 장비 같음) |",
          f"| SNMP | v2c 읽기 전용 `{COMM}` |",
          "| 관리 대역 | NOC 10.255.0.0/24 · Site A 10.255.1.0/24 · Site B 10.255.2.0/24 (게이트웨이 = 각 존 `.1` 관리 라우터) |",
          "| 수집 서버 | NOC → 10.255.0.10 (중앙) · Site A → 10.255.1.10 · Site B → 10.255.2.10 |",
          "| NTP | 자기 존 관리 라우터 (`.1`) |",
          f"| 관리 포트 연결 (PNET) | **{cloud}** |",
          "",
          "## 담당 장비", "",
          "| 장비 | 종류 | 관리 IP |",
          "|---|---|---|"]
    L += [f"| {nm} | {p} | {ip} |" for nm, p, ip, _ in items]
    if key in ("SiteA", "SiteB"):
        L += ["", "## 포트 감시 기준 — 연결된 포트만", "",
              "- Zabbix는 **연결된(up) 포트만** 수집합니다 (가상 장비 부하 때문, 11/30). 포트 `description`은 없어도 됩니다.",
              "- 링크를 새로 연결하면 1시간 안에 자동으로 감시가 시작됩니다. 한 번 감시가 시작된 포트는 끊기면 Link down 경고가 뜹니다.",
              "- `description`(예: `description TO-A-SSP-1`)은 넣으면 경고에 같이 표시돼서 어느 링크인지 알아보기 쉽습니다 (선택)."]
    L += ["", "## 첫 부팅 방법", ""]
    for p in sorted({p for _, p, _, _ in items}):
        L.append(f"- **{p}**: {FIRST[p]}")
    L += ["", "## 장비별 설정", ""]
    for nm, p, ip, cfg in items:
        L += [f"### {nm}  (관리 IP {ip})", "", "```", cfg.rstrip(), "```", ""]
    L += ["## 확인 방법", "",
          "- Nexus: `show interface mgmt0 brief`, `ping 10.255.x.1 vrf management`",
          "- Arista: `show ip interface brief vrf MGMT`, `ping vrf MGMT 10.255.x.1`",
          "- IOS·ASA: `show ip interface brief`, `ping vrf MGMT 10.255.x.1`",
          "- 끝나면 관리망 담당에게 알려 주세요. 관리 서버에서 SSH 접속을 확인하고 MFO가 나머지를 넣습니다.",
          "",
          ""]
    fn = os.path.join(ROOT, "docs", f"Day0_{key}.md")
    with open(fn, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    return fn


def doc_index(owners):
    L = ["# 관리망 Day-0 설정 — 담당자별 안내 (축소 토폴로지, 11/30)", "",
         "> 각 담당자는 자기 담당 페이지의 안내만 보면 됩니다. 순서는 Site A·B·DCI·EXTERNAL 어느 것 먼저 해도 상관없습니다.",
         "",
         "| 담당 | 장비 수 | 페이지 |",
         "|---|---|---|"]
    for key, items in owners.items():
        who, _, _ = OWNER[key]
        L.append(f"| {who} | {len(items)}대 | [Day0_{key}.md](Day0_{key}.md) |")
    L += ["", "## 공통 결정 (모든 담당자 공통)", "",
          f"- 계정: `admin` / `{PW}` (모든 장비)",
          f"- SNMP v2c 커뮤니티: `{COMM}`",
          "- 관리망: NOC 10.255.0.0/24 · Site A 10.255.1.0/24 · Site B 10.255.2.0/24",
          "- Site A = 1세대 VXLAN(Flood & Learn), Site B = 2세대(BGP EVPN)",
          "- Site A 외부망 없음 (EXTERNAL은 Site B만)",
          "- 실습 Site A는 PNET 노드 12대 (슈퍼 스파인 2, OLD·NEW 스파인 각 1, 리프 4, Legacy Border VTEP 2, BGW 2 — 11/30 오후), Site B는 7대",
          "- Zabbix는 연결된(up) 포트만 감시 (`description`은 선택)",
          "",
          "## 끝나면", "",
          "- 각 장비에서 관리망 ping이 되면 관리망 담당에게 알려 주세요.",
          "- 관리 서버에서 SSH로 접속 확인한 뒤 MFO가 나머지 설정(mfo·zabbix 계정, API, SNMP, syslog, NTP)을 자동으로 넣습니다.",
          "",
          ""]
    with open(os.path.join(ROOT, "docs", "관리망_Day0_설정_전달.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def main():
    owners = collect()
    for key in owners:
        doc_one(key, owners[key])
    doc_index(owners)
    for k, v in owners.items():
        print(f"{k}: {len(v)}대 → mgmt/day0/out/{k}/ · docs/Day0_{k}.md")


if __name__ == "__main__":
    main()
