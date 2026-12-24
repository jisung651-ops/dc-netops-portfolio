# 허용 표 (계약 → 실제 허용)

행 = 통신을 시작하는 EPG, 열 = 받는 EPG. ✕ = 차단

### TN-DAEHAN-PAY (mode: whitelist)

| 시작 ↓ / 받는 쪽 → | web | db |
|---|---|---|
| **web** | 같은 EPG | icmp (web-to-db)<br>tcp/3306 (web-to-db) |
| **db** | ✕ | 같은 EPG |

### TN-WEB (mode: whitelist)

| 시작 ↓ / 받는 쪽 → | web | internet |
|---|---|---|
| **web** | 같은 EPG | udp/53 (web-to-dns) |
| **internet** | icmp (inet-to-web)<br>tcp/443 (inet-to-web)<br>tcp/80 (inet-to-web) | 같은 EPG |

### TN-3TIER (mode: whitelist)

| 시작 ↓ / 받는 쪽 → | web | app | db |
|---|---|---|---|
| **web** | 같은 EPG | icmp (any-icmp)<br>tcp/8080 (web-to-app) | icmp (any-icmp) |
| **app** | icmp (any-icmp) | 같은 EPG | icmp (any-icmp)<br>tcp/3306 (app-to-db) |
| **db** | icmp (any-icmp) | icmp (any-icmp) | 같은 EPG |
