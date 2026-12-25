# 8-34 기존 ACI 테넌트 가져오기 (APIC → 정책 파일 → 다시 배포)

DevNet ACI Simulator 에 원래 있던 테넌트를 읽어 `policy/aci_imported.yml` 로 바꾸고, 그 파일을 `LAB8-IMP-<이름>` 으로 다시 배포해 확인했다. 원본은 읽기만 함.

| 원본 | EPG | 외부 EPG | 계약 (common 에서) | 허용 쌍 (EPG 쌍) | 범위 무시하면 | 왕복 (허용 항목) |
|---|---|---|---|---|---|---|
| Heroes | 3 | 1 | 3 (3) | 4 | 4 | 원본 7 · 복사본 7 → **같음** |
| SnV | 8 | 0 | 2 (0) | 4 | 16 | 원본 4 · 복사본 4 → **같음** |

리프 101 규칙 (복사본): 정책 파일에서 계산 22줄 · 실제 22줄 · 빠짐 0 · 남음 0 → **일치** (배포부터 57초)

## 허용 쌍 (범위 적용 뒤)

| 원본 | 소비 → 제공 | 필터 항목 |
|---|---|---|
| Heroes | app → db | tcp/1433, udp/1434 |
| Heroes | web → db | tcp/1433, udp/1434 |
| Heroes | 외부:Heroes_default → app | tcp/9001-9002 |
| Heroes | 외부:Heroes_default → web | tcp/443, tcp/80 |
| SnV | Chaos-Web → Chaos-Database | tcp/1433 |
| SnV | Evolution_X-Web → Evolution_X-Database | tcp/1433 |
| SnV | Power_Up-Web → Power_Up-Database | tcp/1433 |
| SnV | Rescue-Web → Rescue-Database | tcp/1433 |

## 옮기면서 알게 된 것

- 계약 범위(scope)가 중요하다. SnV 의 `database` 계약은 application-profile 범위라 AP 4개 안에서만 Web → Database 가 열린다 (4쌍). 범위를 무시하고 VRF 전체로 펼치면 16쌍이 열려 4배로 넓어진다. 정책 파일은 계약마다 소비 · 제공 한 쌍이라, 가져올 때 범위를 풀어서 쌍으로 적었다.
- 이름 찾기 순서: Heroes 는 계약을 하나도 갖고 있지 않고 `sql` · `web` · `power_up` 을 common 테넌트에서 빌려 쓴다. 가져올 때 common 의 계약 · 필터를 복사해 테넌트 안으로 넣었다.
- 같은 이름의 EPG(SnV 는 AP 마다 Web · Database)가 있어 이름에 AP 를 붙였다. 정책 파일은 테넌트 안에서 EPG 이름이 하나여야 한다.
- 원본 테넌트는 리프에 계약 규칙이 없다 (사전 조사 때 기본 규칙 4줄뿐). 그래서 리프 비교는 복사본으로 했다.
- **구조 차이: BD 하나에 EPG 여러 개.** Heroes 는 BD 1개에 EPG 3개, SnV 는 BD 1개에 EPG 8개다. ACI 는 EPG 를 포트 · VLAN 으로 가르니 같은 서브넷 안에서도 EPG 가 나뉜다. 우리 정책 모델은 네트워크(서브넷) 하나 = EPG 하나이고 리프 ACL 이 IP 대역으로 EPG 를 가르기 때문에, 이런 테넌트는 정책 파일 검사에서 걸린다 (검사 오류 9건). APIC 에는 그대로 배포되고 리프 규칙도 맞지만, lab5 장비(NX-OS · EOS ACL)로는 같은 서브넷 안 EPG 를 나눌 수 없다. 옮기려면 서브넷을 나누거나 호스트 단위(/32) EPG 로 바꿔야 한다.

## 옮기지 못한 것 · 바꾼 것

- Heroes/BD Hero_Land: 서브넷 2개 중 첫 번째(192.168.120.1/22)만 옮김 (정책 파일은 네트워크당 게이트웨이 하나)
- Heroes: L3Out Heroes_external_corporate 의 노드 · 인터페이스 · 라우팅(정적 경로 등)은 옮기지 않음 — 외부 EPG(접두사 · 계약)만
- SnV: 계약 web 는 소비 쪽이 없어 허용 쌍이 없음

정책 파일 검사(lab5 규칙 포함): 오류 9 · 경고 0
- IMP-HEROES: 네트워크 HERO-LAND 이 EPG web 와 db 둘 다에 있음
- IMP-HEROES: 네트워크 HERO-LAND 이 EPG db 와 app 둘 다에 있음
- IMP-SNV: 네트워크 ANTIGRAVITY 이 EPG rescue-web 와 rescue-database 둘 다에 있음
- IMP-SNV: 네트워크 ANTIGRAVITY 이 EPG rescue-database 와 chaos-web 둘 다에 있음
- IMP-SNV: 네트워크 ANTIGRAVITY 이 EPG chaos-web 와 chaos-database 둘 다에 있음
- IMP-SNV: 네트워크 ANTIGRAVITY 이 EPG chaos-database 와 evolution-x-database 둘 다에 있음
- IMP-SNV: 네트워크 ANTIGRAVITY 이 EPG evolution-x-database 와 evolution-x-web 둘 다에 있음
- IMP-SNV: 네트워크 ANTIGRAVITY 이 EPG evolution-x-web 와 power-up-web 둘 다에 있음
