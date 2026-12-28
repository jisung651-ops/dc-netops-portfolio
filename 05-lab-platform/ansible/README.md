# labkit + Ansible

컨트롤러 REST API(포털과 같은 것)를 Ansible 에서 씁니다. API 목록은 포털 **관리 → API** 또는 `/api/openapi.json`.

| 파일 | 내용 |
|---|---|
| `library/labkit_tenant.py` | 테넌트를 있게 · 없게. 포털과 같은 길(미리 보기 → 변경 요청 → 승인 → 적용 · 확인). 이미 같으면 `changed=false` |
| `tenant.yml` | 예시: GREEN 테넌트 → 준수 점검 → 결과 |

## 준비

1. 포털 **관리 → 설정 → API 토큰 → 토큰 만들기**. 원문(`lk_…`)은 한 번만 보입니다.
2. 환경 변수

```sh
export LABKIT_URL=https://<컨트롤러 주소>
export LABKIT_TOKEN=lk_...
ansible-playbook ansible/tenant.yml -e fabric=pol
```

`ansible.cfg` 가 없으면 `-M ansible/library` 를 붙이거나 플레이북 옆 `library/` 를 그대로 둡니다 (Ansible 이 플레이북 옆 `library/` 를 찾음).

## 모듈 인자 (labkit_tenant)

| 인자 | 뜻 |
|---|---|
| `url` · `token` | 컨트롤러 주소 · API 토큰 |
| `fabric` · `name` | 패브릭 · 테넌트 이름 |
| `l3vni` · `l3vlan` · `vlans` | `state: present` 일 때. `vlans` = `[{id, vni, gateway}]` |
| `state` | `present`(기본) · `absent` |
| `approve` | `true`(기본)면 바로 승인해 장비까지. `false` 면 변경 요청만 만들고 포털에서 승인 |
| `note` | 변경 요청에 남길 메모 |

바꾸는 요청은 모두 컨트롤러 **감사 기록**에 토큰 이름과 함께 남습니다. `--check` 를 주면 바뀔 테넌트 목록만 보여 줍니다.
