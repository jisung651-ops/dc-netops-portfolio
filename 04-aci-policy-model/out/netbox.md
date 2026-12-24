# 8-10 NetBox 를 원본 데이터로

- NetBox http://10.99.34.150:8000

- push: 테넌트 {'같음': 10}
- NetBox 객체 수: tenants 10, vrfs 8, route-targets 8, vlans 11, l2vpns 11, prefixes 11, ip-addresses 11
- 왕복(파일 → NetBox → 파일): 차이 0건 — 일치

## NetBox 변경 → 정책 파일 시연

- NetBox 에 PAY-API(VLAN 222 · VNI 10222 · 10.2.222.1/24 · Site B) 추가
- pull 결과 차이: 1건 (PAY-API 1건이 정상)
- lab5 정책 검사: 오류 0 · 경고 0
- 배치 계산: PAY-API 가 들어갈 장비 = B-LF-1, B-LF-2
- 이 파일을 MFO 콘솔에 올리면 그 장비들에 VLAN·VNI·SVI 설정이 생성됨 (여기서는 배포 안 함)
