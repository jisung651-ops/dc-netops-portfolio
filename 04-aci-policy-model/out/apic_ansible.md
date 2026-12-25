# 8-35 같은 정책을 REST 도구와 cisco.aci Ansible 로 — APIC 에 남은 것 비교

`policy/aci.yml` 하나에서 출발. REST 도구는 render_apic 트리를 POST 한 번으로, Ansible 은 같은 트리를 모듈별 목록으로 풀어 (`out/ansible/aci_vars.yml`) `ansible/aci_lab8.yml` 로 올렸다. 각각 올린 직후 테넌트 아래 객체를 설정 속성(config-only)까지 찍어 비교.

| | REST (apic_push) | Ansible (cisco.aci 2.13) |
|---|---|---|
| APIC 호출 | POST 1번 | 모듈 호출 95번 (호출마다 로그인) |
| 걸린 시간 | 1.6초 | 677.8초 |
| 남은 객체 | 175 | 175 |
| 다시 실행 | 같은 POST (바뀐 것 알 수 없음) | 366.9초, changed 0건 → **멱등** |
| 지우기 | 테넌트 status=deleted | `-e st=absent` 21.2초 |

객체 비교: 빠짐 0 · 더 생김 0 · 속성 차이 1 → 차이 있음

- 속성 `uni/tn-LAB8-TN-WEB/out-L3OUT-internet/instP-internet`: prio REST=unspecified / Ansible=level3

모듈별 호출 수: tenants 3, vrfs 3, vzany 2, bds 7, subnets 7, filters 12, entries 13, contracts 6, subjects 8, subject_filters 10, aps 3, epgs 6, epg_contracts 8, l3outs 1, extepgs 1, extsubnets 1, extepg_contracts 2, pbr 1, pbr_dest 1

정리 뒤 남은 LAB8 테넌트: 0
