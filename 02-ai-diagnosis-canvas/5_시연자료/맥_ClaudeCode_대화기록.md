# 맥 Claude Code에서 netmcp 사용 (12/12)

질문:

> netmcp 도구로 B-LF-1 의 'show ip bgp summary' 를 조회하고, 지금 Zabbix 장애 수와 MFO 드리프트 건수를 확인해서 한국어 표로 짧게 답해.

## 도구: device_show {"device": "B-LF-1", "command": "show ip bgp summary"}

```
BGP summary information for VRF default
Router identifier 172.16.2.41, local AS number 65002
Neighbor Status Codes: m - Under maintenance
  Description              Neighbor V AS           MsgRcvd   MsgSent  InQ OutQ  Up/Down State   PfxRcd PfxAcc
```

## 도구: zabbix_problems {}

```
[]
```

## 도구: mfo_drift {}

```
{
 "checked_at": "2026-12-12 19:06:23",
 "policy_commit": "1f0a654",
 "total": 0,
 "state_help": "missing=정책에 있는데 장비에 없음, extra=장비에만 있음, diff=값이 다름",
 "time_help": "checked_at = MFO 가 장비 설정을 마지막으로 읽고 비교한 시각 (주기 자동). backup_at = 그 장비 설정이 마지막으로 '바뀐' 시각 — 안 바뀌면 옛 날짜 그대로라 오래된 점검이 아니다",
 "items": []
}
```

## 도구: device_show {"device": "B-LF-1", "command": "show bgp evpn summary"}

```
BGP summary information for VRF default
Router identifier 172.16.2.41, local AS number 65002
Neighbor Status Codes: m - Under maintenance
  Description              Neighbor    V AS           MsgRcvd   MsgSent  InQ OutQ  Up/Down State   PfxRcd PfxAcc
  B-SP-1                   172.16.2.21 4 65002          17289     19519    0    0 20:26:29 Estab   54     54
  B-SP-2                   172.16.2.22 4 65002          17256     19477    0    0 20:26:29 Estab   54     54
```

## 답 (10.7초)

세 가지 모두 확인했고 이상은 없습니다.

| 항목 | 결과 |
|---|---|
| B-LF-1 `show ip bgp summary` | 피어 0개 (AS 65002, router-id 172.16.2.41) |
| B-LF-1 `show bgp evpn summary` (추가 확인) | B-SP-1·B-SP-2 둘 다 Estab, 20시간 26분째 유지, 각 54개 경로 수신 |
| Zabbix 장애 (경고 이상) | 0건 |
| MFO 드리프트 | 0건 (점검 12/12 19:06, 정책 1f0a654) |

`show ip bgp summary`에 피어가 없는 건 장애가 아닙니다. 이 장비는 IPv4 BGP를 쓰지 않고 스파인과 EVPN으로만 BGP를 맺습니다. 그래서 EVPN 요약을 한 번 더 조회했고, 스파인 두 대와 정상으로 연결되어 있습니다.
