# 8-1 실증 결과 — 호스트 분산 방화벽

- 시각: 2026-12-23 20:50
- 테넌트: TN-DAEHAN-PAY (B-LF-1 Anycast GW 라우팅)

## 기준 (규칙 없음)

| 출발 | 도착 | 서비스 | 정책 기대 | 실측 | 일치 |
|---|---|---|---|---|---|
| pay-web-1 | pay-db-1 | tcp/3306 | 허용 | 통함 | ○ |
| pay-web-1 | pay-db-1 | tcp/8080 | 허용 | 통함 | ○ |
| pay-web-1 | pay-db-1 | icmp | 허용 | 통함 | ○ |
| pay-db-1 | pay-web-1 | tcp/80 | 허용 | 통함 | ○ |
| pay-db-1 | pay-web-1 | icmp | 허용 | 통함 | ○ |

## 규칙 적용 (whitelist)

| 출발 | 도착 | 서비스 | 정책 기대 | 실측 | 일치 |
|---|---|---|---|---|---|
| pay-web-1 | pay-db-1 | tcp/3306 | 허용 (web-to-db) | 통함 | ○ |
| pay-web-1 | pay-db-1 | tcp/8080 | 차단 | 막힘 | ○ |
| pay-web-1 | pay-db-1 | icmp | 허용 (web-to-db) | 통함 | ○ |
| pay-db-1 | pay-web-1 | tcp/80 | 차단 | 막힘 | ○ |
| pay-db-1 | pay-web-1 | icmp | 차단 | 막힘 | ○ |

## 규칙 카운터 (적용 후)

### pay-web-1
```
Chain L8-WEB (1 references)
    pkts      bytes target     prot opt in     out     source               destination         
       5      332 ACCEPT     all  --  *      *       0.0.0.0/0            0.0.0.0/0            ctstate RELATED,ESTABLISHED
       0        0 ACCEPT     icmp --  *      *       0.0.0.0/0            0.0.0.0/0            icmptype 0
       0        0 ACCEPT     all  --  *      *       10.2.220.0/24        0.0.0.0/0            /* 같은 EPG web */
       4      288 DROP       all  --  *      *       10.2.221.0/24        0.0.0.0/0            /* VRF 안 다른 EPG */
       0        0 DROP       all  --  *      *       0.0.0.0/0            0.0.0.0/0            /* whitelist 기본 차단 */
```

### pay-db-1
```
Chain L8-DB (1 references)
    pkts      bytes target     prot opt in     out     source               destination         
       4      240 ACCEPT     all  --  *      *       0.0.0.0/0            0.0.0.0/0            ctstate RELATED,ESTABLISHED
       0        0 ACCEPT     icmp --  *      *       0.0.0.0/0            0.0.0.0/0            icmptype 0
       0        0 ACCEPT     all  --  *      *       10.2.221.0/24        0.0.0.0/0            /* 같은 EPG db */
       1       60 ACCEPT     tcp  --  *      *       10.2.220.0/24        0.0.0.0/0            tcp dpt:3306 /* web-to-db ← web */
       1       84 ACCEPT     icmp --  *      *       10.2.220.0/24        0.0.0.0/0            icmptype 8 /* web-to-db ← web */
       2      120 DROP       all  --  *      *       10.2.220.0/24        0.0.0.0/0            /* VRF 안 다른 EPG */
       0        0 DROP       all  --  *      *       0.0.0.0/0            0.0.0.0/0            /* whitelist 기본 차단 */
```
