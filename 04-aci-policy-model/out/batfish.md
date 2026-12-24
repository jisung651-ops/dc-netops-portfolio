# Batfish 배포 전 검증

- 스냅샷: Site B 설정 8개 (12/12 evidence) + lab8 ACL {'B-BL-1': 18, 'B-BL-2': 18, 'B-LF-1': 146, 'B-LF-2': 146}

## 설정 점검

| 항목 | 결과 |
|---|---|
| 파싱 | PARTIALLY_UNRECOGNIZED 8 |
| 정의 안 된 참조 | 0건 |
| BGP 세션 호환 | UNIQUE_MATCH 24, UNKNOWN_REMOTE 7 |

## 계약 형식 검증 (B-LF-1 EPG ACL, 31항목, 위반 0)

| 테넌트 | 출발 EPG | 도착 EPG | 검사 | 결과 | 반례·비고 |
|---|---|---|---|---|---|
| TN-DAEHAN-PAY | web | db | tcp 계약 밖 포트 (1-3305,3307-65535) | ○ |  |
| TN-DAEHAN-PAY | web | db | tcp/3306 계약 허용 | ○ | Action=PERMIT |
| TN-DAEHAN-PAY | web | db | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-DAEHAN-PAY | web | db | icmp echo 허용이어야 | ○ | start=b-lf-1 [10.2.220.0->10.2.221.0 ICMP (type=8, code=0)] |
| TN-DAEHAN-PAY | db | web | tcp 계약 밖 포트 (1-65535) | ○ |  |
| TN-DAEHAN-PAY | db | web | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-DAEHAN-PAY | db | web | icmp echo 차단이어야 | ○ |  |
| TN-WEB | web | internet | tcp 계약 밖 포트 (1-65535) | ○ |  |
| TN-WEB | web | internet | udp 계약 밖 포트 (1-52,54-65535) | ○ |  |
| TN-WEB | web | internet | udp/53 계약 허용 | ○ | Action=PERMIT |
| TN-WEB | web | internet | icmp echo 차단이어야 | ○ |  |
| TN-3TIER | web | app | tcp 계약 밖 포트 (1-8079,8081-65535) | ○ |  |
| TN-3TIER | web | app | tcp/8080 계약 허용 | ○ | Action=PERMIT |
| TN-3TIER | web | app | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | web | app | icmp echo 허용이어야 | ○ | start=b-lf-1 [10.2.240.0->10.2.241.0 ICMP (type=8, code=0)] |
| TN-3TIER | web | db | tcp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | web | db | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | web | db | icmp echo 허용이어야 | ○ | start=b-lf-1 [10.2.240.0->10.2.242.0 ICMP (type=8, code=0)] |
| TN-3TIER | app | web | tcp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | app | web | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | app | web | icmp echo 허용이어야 | ○ | start=b-lf-1 [10.2.241.0->10.2.240.0 ICMP (type=8, code=0)] |
| TN-3TIER | app | db | tcp 계약 밖 포트 (1-3305,3307-65535) | ○ |  |
| TN-3TIER | app | db | tcp/3306 계약 허용 | ○ | Action=PERMIT |
| TN-3TIER | app | db | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | app | db | icmp echo 허용이어야 | ○ | start=b-lf-1 [10.2.241.0->10.2.242.0 ICMP (type=8, code=0)] |
| TN-3TIER | db | web | tcp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | db | web | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | db | web | icmp echo 허용이어야 | ○ | start=b-lf-1 [10.2.242.0->10.2.240.0 ICMP (type=8, code=0)] |
| TN-3TIER | db | app | tcp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | db | app | udp 계약 밖 포트 (1-65535) | ○ |  |
| TN-3TIER | db | app | icmp echo 허용이어야 | ○ | start=b-lf-1 [10.2.242.0->10.2.241.0 ICMP (type=8, code=0)] |
