# 8-16 SONiC 가상 스위치에 lab8 리프 ACL — 설치는 되고, 집행은 안 된다

공식 SONiC 빌드(`sonic-build.azurewebsites.net`, master, `docker-sonic-vs.gz` 236MB)를 서버 A docker 에 올렸다.
`python sonic/sv.py up | acl | down`

```
sv-h1 (web 10.10.100.11) ─ eth1 = Ethernet0 ┐
                                       docker-sonic-vs (라우티드 포트 10.10.100.1 / 10.10.200.1)
sv-h2 (db  10.10.200.12) ─ eth2 = Ethernet4 ┘
```

## 규칙 변환 (`lib/render_sonic.py`)
8-11 과 같은 `compile.leaf_rules` (상태 없는 리프 ACL) → `ACL_TABLE` (type L3, stage ingress, 포트) + `ACL_RULE`
(PRIORITY, PACKET_ACTION, SRC_IP, DST_IP, IP_PROTOCOL, L4_SRC/DST_PORT, ICMP_TYPE). 결과: `out/sonic_acl.json`

| 단계 | 결과 |
|---|---|
| CONFIG_DB (`sonic-cfggen --write-to-db`) | 표 2 · 규칙 10 |
| orchagent | `Successfully created ACL rule RULE_n in table L8_TN_MH_WEB/DB` |
| ASIC_DB (SAI 객체) | ACL_TABLE 3 · ACL_ENTRY 10 |

## 실측
| 시험 | 계약 | ACL 없이 | ACL 적용 |
|---|---|---|---|
| web→db tcp/3306 | 허용 | 통함 | 통함 |
| web→db tcp/8080 | 차단 | 통함 | **통함** |
| web→db ping | 허용 | 통함 | 통함 |
| db→web tcp/80 | 차단 | 통함 | **통함** |
| db→web ping | 차단 | 통함 | **통함** |

제어 평면(CONFIG_DB → orchagent → SAI)은 끝까지 맞게 내려가지만, 가상 데이터 평면(vslib)은 ACL 을 패킷에 적용하지 않는다. 8-1 의 vEOS-lab·N9Kv 와 같은 한계다. 실제 ASIC 이 있는 SONiC 스위치에서는 이 ASIC_DB 항목이 하드웨어 TCAM 으로 내려간다. 패킷 집행까지 보려면 데이터 평면이 VPP 인 SONiC-VPP 가 필요한데, 공식 빌드 서버에 산출물이 없어 이번엔 하지 않았다.

## 실측에서 나온 함정
| 함정 | 증상 | 해결 |
|---|---|---|
| 시스템 MAC | orchagent·vlanmgrd 종료 (`can't parse mac address ''`), PortInitDone 안 됨 | start.sh 가 eth0 MAC 을 시스템 MAC 으로 씀 → 받침 컨테이너를 `--network none` 대신 기본 망으로 |
| 체크섬 오프로드 | ACL 없이도 TCP 만 실패, ping 은 통함 | vslib 가 사용자 공간에서 패킷을 넘겨 체크섬 미완성 TCP 가 버려짐 → 호스트·스위치 veth `ethtool -K tx off` |

## 정리
| 플랫폼 | ACL 설치 | 패킷 집행 |
|---|---|---|
| vEOS-lab (8-1) | 거부 | — |
| N9Kv (8-1) | 받음 | 안 함 |
| SONiC-VS (이번) | 받음 (ASIC_DB 10) | 안 함 |
| 리눅스 리프 iptables (8-11) | 받음 | **함 5/5** |
| Cilium eBPF (8-15) | 받음 | **함 32/32** |
