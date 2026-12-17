# MFO 플레이북 정리 — 사용 중인 플레이북 5개 · 공통 작업 2개 · 전체 내용

> 기준: 12/02 저장소 (`mfo/ansible/`). 실행 횟수는 중앙 작업 기록(`/opt/mfo/logs/central_jobs.tsv`) 12/02 저녁 기준.
> 모든 플레이북은 **사이트 컨트롤러**(MGMT-SRV-A · B)가 **자기 사이트 장비에만** 실행한다. 중앙은 "정책 버전 X 로 플레이북 Y" 지시만 보낸다.
> 템플릿 변환(정책 → 장비 설정 파일)은 플레이북 안에서 파이썬 도구 `mfo/run render`(Jinja2)가 하고, Ansible 은 그 파일을 장비에 넣는다.

---

## 1. 한눈에

| 플레이북 | 하는 일 | 대상 장비 | 접속 | 누가 부르나 | 실행 횟수 |
|---|---|---|---|---|---|
| **00_precheck** | 접속 · OS 버전 확인 (Arista 4.30 미만이면 경고) | Nexus · Arista 전체 | API (처음엔 `-e mfo_ssh=true` 로 SSH) | 사람 (명령줄) | 기록 없음 (구축 초기) |
| **01_mgmt_baseline** | **Day-1** 관리 공통 설정: 계정 mfo · zabbix, NX-API/eAPI, SNMP + ACL, 트랩, syslog 2곳, NTP, 관리 SSH ACL | Nexus · Arista 전체 | **SSH + admin** (API 가 아직 꺼져 있어서) | `mfo-central run`, **ZTP 합류 때 콘솔이 자동** | 45 |
| **02_tenants_deploy** | 정책(tenants.yml)대로 테넌트 넣기: VRF · VLAN · VNI · 게이트웨이 · EVPN | 리프 · 보더 · BGW | API (`mfo` 계정) | 콘솔 **배포**, **원복** 2단계 | 29 |
| **03_tenants_reclaim** | 이전 정책에는 있고 지금 정책에는 없는 테넌트만 지움 (`no` 명령) | 리프 · 보더 · BGW | API | 콘솔 **회수**, **원복** 1단계 | 4 |
| **04_backup** | running-config 읽어서 백업 (드리프트 점검의 바탕) | Nexus · Arista 전체 | API | 콘솔 **장비 설정 읽기**, **1시간 자동 점검**, 10분 뒤 재시도 | 72 |

| 공통 작업 | 하는 일 |
|---|---|
| `tasks/push_config.yml` | 장비 한 대에 설정 파일 넣기 — 직전 백업 → 계정 줄은 user 모듈로 따로(없을 때만 만듦) → **장비에 없는 줄만 넣음**(`match: line`) → **바뀐 경우에만 저장**(`save_when: changed`). `--check --diff` 면 바뀔 줄만 보여 줌 |
| `tasks/log_change.yml` | 누가 · 언제 · 무엇을 · 어느 장비에 · 어떤 정책 버전으로 했는지 한 줄 기록 |

**콘솔 버튼 ↔ 플레이북**

| 콘솔 버튼 | 실행 |
|---|---|
| 배포 | 02 |
| 회수 | 03 |
| **원복** | **03 → 02** (이전 정책 버전에 없는 것 회수 → 그 버전대로 배포) |
| 장비 설정 읽기 · 1시간 자동 점검 · 10분 뒤 재시도 | 04 |
| ZTP 승인 → 합류 | 01 (그 장비만, 자동) |
| (버튼 없음) | 00, 01 전체는 `mfo-central run` 명령 |

---

## 2. 공통 모양 (01 · 02 · 03)

```
Play 1  (localhost = 사이트 컨트롤러)  템플릿 변환: mfo/run render → out/deploy/<장비>.cfg
        ※ 정책 검사에서 오류가 나면 여기서 멈춤 → 장비에는 아무것도 안 감
Play 2  (장비, 5대씩)                   tasks/push_config.yml 로 넣기
Play 3  (localhost)                     tasks/log_change.yml 로 기록
```

| 플레이북 | Play 1 템플릿 (`mfo/templates/`) | 만드는 파일 |
|---|---|---|
| 01 | `mgmt_nxos.j2` · `mgmt_eos.j2` | `<장비>.mgmt.cfg` |
| 02 | `nxos.j2` (EVPN) · `nxos_fl.j2` (1세대 F&L) · `eos.j2` — 장비의 `overlay` 로 고름 | `<장비>.cfg` |
| 03 | `nxos_delete.j2` · `nxos_fl_delete.j2` · `eos_delete.j2` | `<장비>.delete.cfg` (`no` 명령이라 줄 비교 없이 전부 보냄) |

**안전장치**
- 사이트 컨트롤러는 **허용 목록의 플레이북 5개만** 받음 (다른 이름은 400 거부), **자기 사이트 장비만** 받음 (403 거부).
- **ZTP 후보**(합류 전)에는 00 · 01 · 04 만 허용.
- 기본은 **미리보기**(`--check --diff`). 장비에 있는 줄은 다시 안 넣어 **여러 번 돌려도 같은 결과** (Day-1 다시 돌리면 0줄).
- 넣기 직전 장비별 백업 → 작업이 끝나면 중앙 `backups.git` 에 바뀐 것만 커밋.

---

## 3. 실행 환경 — 설정 · 변수

평소 접속은 **`mfo` 계정 + HTTPS API**(NX-API · eAPI, 443, 관리 VRF). Day-1 첫 적용만 `admin` + SSH.

`mfo/ansible/ansible.cfg` (18줄)

```ini
# MFO Ansible 설정 — 이 폴더(mfo/ansible)에서 실행하거나 ANSIBLE_CONFIG로 지정
# 실행 위치: 사이트 컨트롤러(MGMT-SRV-A/B)는 자기 사이트만 --limit site_a / site_b
[defaults]
inventory = ./inventory.yml
host_key_checking = False
retry_files_enabled = False
timeout = 30
forks = 10
result_format = yaml
interpreter_python = auto_silent

[persistent_connection]
command_timeout = 120
connect_timeout = 30

[paramiko_connection]
look_for_keys = False
```

`mfo/ansible/group_vars/all.yml` (14줄)

```yaml
# 공통 변수 — 장비 공통 암호 CHANGE_ME, SNMP 커뮤니티 CHANGE_ME_SNMP (11/29 결정, 실습용 평문 허용)
#   바꿔야 하면 환경 변수 MFO_DEVICE_PASSWORD / MFO_SNMP_COMMUNITY 로 덮어씀
#   MFO_OPERATOR         실행자 이름 (변경 기록용, 없으면 OS 사용자 이름)
mfo_root: "{{ playbook_dir }}/../.."
mfo_run: "{{ mfo_root }}/run"
mfo_out: "{{ mfo_root }}/out/deploy"
mfo_backup_dir: "{{ mfo_root }}/backups"
mfo_change_log: "{{ mfo_root }}/logs/change_log.tsv"
mfo_operator: "{{ lookup('env', 'MFO_OPERATOR') | default(lookup('env', 'USER'), true) }}"

# 평소 접속 계정 = mfo (API). 관리 기본 설정 첫 적용만 admin + SSH (01_mgmt_baseline.yml)
ansible_user: mfo
ansible_password: "{{ lookup('env', 'MFO_DEVICE_PASSWORD') | default('CHANGE_ME', true) }}"
```

`mfo/ansible/group_vars/nxos.yml` (6줄)

```yaml
# Nexus — NX-API (HTTPS 443, 관리 VRF). 관리 기본 설정(Day-1)이 들어간 뒤부터 사용 가능
ansible_network_os: cisco.nxos.nxos
ansible_connection: ansible.netcommon.httpapi
ansible_httpapi_use_ssl: true
ansible_httpapi_validate_certs: false
ansible_httpapi_port: 443
```

`mfo/ansible/group_vars/eos.yml` (8줄)

```yaml
# Arista — eAPI (HTTPS 443, MGMT VRF). 관리 기본 설정(Day-1)이 들어간 뒤부터 사용 가능
ansible_network_os: arista.eos.eos
ansible_connection: ansible.netcommon.httpapi
ansible_httpapi_use_ssl: true
ansible_httpapi_validate_certs: false
ansible_httpapi_port: 443
ansible_become: true
ansible_become_method: enable
```

---

## 4. 플레이북 전체 내용

### 4-1. 00_precheck — 사전 점검

구축 초기에 장비마다 접속이 되는지, OS 버전이 EVPN 에 맞는지 확인. 장비를 바꾸지 않는다.

`mfo/ansible/playbooks/00_precheck.yml` (31줄)

```yaml
# 사전 점검 — 접속 확인, 장비 버전 확인 (Arista 4.30 미만이면 multi-agent 경고)
# 실행: ansible-playbook playbooks/00_precheck.yml [--limit site_a]
# 처음(관리 기본 설정 전)에는 API가 꺼져 있으므로 SSH로: -e mfo_ssh=true
- name: 장비 사전 점검
  hosts: nxos:eos
  gather_facts: false
  vars:
    ansible_connection: "{{ 'ansible.netcommon.network_cli' if (mfo_ssh | default(false) | bool) else 'ansible.netcommon.httpapi' }}"
    ansible_user: "{{ 'admin' if (mfo_ssh | default(false) | bool) else 'mfo' }}"
  tasks:
    - name: Nexus 버전
      cisco.nxos.nxos_facts:
        gather_subset: min
      when: ansible_network_os == 'cisco.nxos.nxos'

    - name: Arista 버전
      arista.eos.eos_facts:
        gather_subset: min
      when: ansible_network_os == 'arista.eos.eos'

    - name: Arista 4.30 미만이면 EVPN multi-agent 설정 필요 (구축 담당 Day-0)
      ansible.builtin.debug:
        msg: "{{ inventory_hostname }} EOS {{ ansible_net_version }} — 4.30 미만: service routing protocols model multi-agent + 재부팅 필요"
      when:
        - ansible_network_os == 'arista.eos.eos'
        - ansible_net_version is version('4.30', '<')

    - name: 요약
      ansible.builtin.debug:
        msg: "{{ inventory_hostname }} ({{ mfo_site }}/{{ mfo_role }}) {{ ansible_net_hostname | default('?') }} {{ ansible_net_version | default('?') }}"
```

### 4-2. 01_mgmt_baseline — 관리 기본 설정 (Day-1)

관제 · 자동화가 쓰는 계정 · API · SNMP · 로그 · 시각을 전 장비에 같은 기준으로 넣는다. API 가 아직 꺼진 상태에서 시작하므로 **SSH + admin** 으로 접속한다. 접속 경로(관리 IP · 기본 경로 · admin · SSH)는 건드리지 않는다.
예: Site B 컨트롤러가 돌리면 사이트 서버 `10.255.2.10`, NTP `10.255.2.1` 로 채워진다.

`mfo/ansible/playbooks/01_mgmt_baseline.yml` (46줄)

```yaml
# 관리 기본 설정 (Day-1) — 계정 mfo·zabbix, NX-API/eAPI, SNMP, syslog, NTP, 시간대, LLDP
# 첫 적용은 API가 꺼져 있으므로 SSH + admin 으로 접속한다 (Day-0에서 구축 담당이 열어 둔 경로)
# 템플릿은 접속 경로(관리 IP·기본 경로·admin·SSH)를 건드리지 않는다
# 실행:
#   (암호 CHANGE_ME·커뮤니티 CHANGE_ME_SNMP 기본값. 다른 값이면 MFO_DEVICE_PASSWORD·MFO_SNMP_COMMUNITY)
#   ansible-playbook playbooks/01_mgmt_baseline.yml --limit site_a --check --diff   # 미리 보기
#   ansible-playbook playbooks/01_mgmt_baseline.yml --limit site_a                  # 적용
- name: 관리 기본 설정 파일 만들기 (장비에 넣지 않음)
  hosts: localhost
  connection: local
  gather_facts: false
  tags: [render]
  tasks:
    - name: 실행 시각
      ansible.builtin.set_fact:
        mfo_stamp_fact: "{{ now(fmt='%Y%m%d-%H%M%S') }}"

    - name: 설정 생성 (주석 제거본)
      ansible.builtin.command: "{{ mfo_run }} render --mgmt --plain --out {{ mfo_out }}"
      changed_when: false
      check_mode: false

- name: 관리 기본 설정 넣기
  hosts: nxos:eos
  gather_facts: false
  serial: 5
  vars:
    ansible_connection: ansible.netcommon.network_cli
    ansible_user: admin
    mfo_stamp: "{{ hostvars['localhost']['mfo_stamp_fact'] }}"
  tasks:
    - name: 설정 넣기
      ansible.builtin.include_tasks: ../tasks/push_config.yml
      vars:
        cfg_file: "{{ mfo_out }}/{{ inventory_hostname }}.mgmt.cfg"

- name: 변경 기록
  hosts: localhost
  connection: local
  gather_facts: false
  vars:
    mfo_job: 관리 기본 설정
    mfo_changed_hosts: "{{ groups['all'] | map('extract', hostvars) | selectattr('mfo_changed', 'defined') | selectattr('mfo_changed') | map(attribute='inventory_hostname') | list }}"
  tasks:
    - ansible.builtin.include_tasks: ../tasks/log_change.yml
```

### 4-3. 02_tenants_deploy — 테넌트 배포

정책 파일대로 리프 · 보더 · BGW 에 테넌트를 넣는다. 정책 검사에 걸리면 Play 1 에서 멈춘다. 장비에 이미 있는 줄은 건너뛰어, 수동 구축분과 같으면 바뀌는 것이 없다.

`mfo/ansible/playbooks/02_tenants_deploy.yml` (43줄)

```yaml
# 테넌트 배포 — 정책 파일(policy/tenants.yml)대로 leaf·border·bgw 에 넣는다
# 장비에 이미 있는 줄은 건너뛰고(match line) 없는 줄만 넣는다 → 수동 구축분과 같으면 바뀌는 것 없음
# 실행:
#   mfo/run validate --strict                                                 # 정책 검사 먼저
#   ansible-playbook playbooks/02_tenants_deploy.yml --check --diff           # 미리 보기 (바뀔 줄만)
#   ansible-playbook playbooks/02_tenants_deploy.yml [--limit site_b]         # 적용
- name: 테넌트 설정 파일 만들기 (장비에 넣지 않음)
  hosts: localhost
  connection: local
  gather_facts: false
  tags: [render]
  tasks:
    - name: 실행 시각
      ansible.builtin.set_fact:
        mfo_stamp_fact: "{{ now(fmt='%Y%m%d-%H%M%S') }}"

    - name: 정책 검사 + 설정 생성 (오류가 있으면 여기서 멈춤)
      ansible.builtin.command: "{{ mfo_run }} render --plain --out {{ mfo_out }}"
      changed_when: false
      check_mode: false

- name: 테넌트 설정 넣기
  hosts: leaf:border:bgw:vtep   # vtep = Site A BVTEP (12/01 F&L 포함)
  gather_facts: false
  serial: 5
  vars:
    mfo_stamp: "{{ hostvars['localhost']['mfo_stamp_fact'] }}"
  tasks:
    - name: 설정 넣기
      ansible.builtin.include_tasks: ../tasks/push_config.yml
      vars:
        cfg_file: "{{ mfo_out }}/{{ inventory_hostname }}.cfg"

- name: 변경 기록
  hosts: localhost
  connection: local
  gather_facts: false
  vars:
    mfo_job: 테넌트 배포
    mfo_changed_hosts: "{{ groups['all'] | map('extract', hostvars) | selectattr('mfo_changed', 'defined') | selectattr('mfo_changed') | map(attribute='inventory_hostname') | list }}"
  tasks:
    - ansible.builtin.include_tasks: ../tasks/log_change.yml
```

### 4-4. 03_tenants_reclaim — 테넌트 회수

이전 정책(`old_policy`)에는 있고 지금 정책에는 없는 VRF · 네트워크만 지운다. 원복 때는 콘솔이 "이전 버전"을 이전 정책으로 넘긴다. `no` 명령은 장비에 없는 줄이라 줄 비교(`match: none`) 없이 전부 보낸다.

`mfo/ansible/playbooks/03_tenants_reclaim.yml` (54줄)

```yaml
# 테넌트 회수 — 이전 정책에는 있고 현재 정책에는 없는 VRF·네트워크만 지운다
# 예: MFO 시연으로 추가한 테넌트를 정책에서 빼고 회수
# 실행:
#   ansible-playbook playbooks/03_tenants_reclaim.yml -e old_policy=/경로/이전_tenants.yml --check --diff
#   ansible-playbook playbooks/03_tenants_reclaim.yml -e old_policy=/경로/이전_tenants.yml
#   (이전 정책은 git 에서: git show HEAD~1:lab5_final_project/mfo/policy/tenants.yml > /tmp/old.yml)
- name: 회수 설정 파일 만들기 (장비에 넣지 않음)
  hosts: localhost
  connection: local
  gather_facts: false
  tags: [render]
  tasks:
    - name: 이전 정책 파일 지정 확인
      ansible.builtin.assert:
        that: old_policy is defined
        fail_msg: "-e old_policy=이전정책.yml 이 필요합니다"

    - name: 실행 시각
      ansible.builtin.set_fact:
        mfo_stamp_fact: "{{ now(fmt='%Y%m%d-%H%M%S') }}"

    - name: 지난 회수 파일 지우기 (이번에 회수할 장비만 남기려고)
      ansible.builtin.shell: "rm -f {{ mfo_out }}/*.delete.cfg"
      changed_when: false
      check_mode: false

    - name: 회수 설정 생성
      ansible.builtin.command: "{{ mfo_run }} render --plain --old {{ old_policy }} --out {{ mfo_out }}"
      changed_when: false
      check_mode: false

- name: 회수 설정 넣기 (회수 파일이 있는 장비만)
  hosts: leaf:border:bgw:vtep   # vtep = Site A BVTEP (12/01 F&L 포함)
  gather_facts: false
  serial: 5
  vars:
    mfo_stamp: "{{ hostvars['localhost']['mfo_stamp_fact'] }}"
  tasks:
    - name: 설정 넣기 (no 명령은 장비에 없는 줄이라 그대로 전부 보냄)
      ansible.builtin.include_tasks: ../tasks/push_config.yml
      vars:
        cfg_file: "{{ mfo_out }}/{{ inventory_hostname }}.delete.cfg"
        cfg_match: none

- name: 변경 기록
  hosts: localhost
  connection: local
  gather_facts: false
  vars:
    mfo_job: 테넌트 회수
    mfo_changed_hosts: "{{ groups['all'] | map('extract', hostvars) | selectattr('mfo_changed', 'defined') | selectattr('mfo_changed') | map(attribute='inventory_hostname') | list }}"
  tasks:
    - ansible.builtin.include_tasks: ../tasks/log_change.yml
```

### 4-5. 04_backup — 설정 백업

running-config 를 읽어 저장한다. 1시간 자동 점검 · 장비 설정 읽기 · 재시도가 모두 이것이고, 드리프트 점검은 이 백업으로 계산한다.

`mfo/ansible/playbooks/04_backup.yml` (24줄)

```yaml
# 설정 백업 — 모든 Nexus·Arista 의 running-config 를 mfo/backups/<장비>/ 에 저장 (원복 기준)
# 실행: ansible-playbook playbooks/04_backup.yml [--limit site_a]
- name: 설정 백업
  hosts: nxos:eos
  gather_facts: false
  vars:
    mfo_stamp: "{{ now(fmt='%Y%m%d-%H%M%S') }}"
  tasks:
    - name: Nexus 백업
      cisco.nxos.nxos_config:
        backup: true
        backup_options:
          dir_path: "{{ mfo_backup_dir }}/{{ inventory_hostname }}"
          filename: "{{ inventory_hostname }}_{{ mfo_stamp }}.cfg"
      when: ansible_network_os == 'cisco.nxos.nxos'

    - name: Arista 백업
      arista.eos.eos_config:
        backup: true
        backup_options:
          dir_path: "{{ mfo_backup_dir }}/{{ inventory_hostname }}"
          filename: "{{ inventory_hostname }}_{{ mfo_stamp }}.cfg"
      when: ansible_network_os == 'arista.eos.eos'
```

---

## 5. 공통 작업 전체 내용

### 5-1. push_config — 장비 한 대에 설정 넣기

`mfo/ansible/tasks/push_config.yml` (102줄)

```yaml
# 장비 한 대에 설정 파일을 넣는 공통 작업 (플랫폼별 모듈 선택)
# 변수: cfg_file (넣을 파일), cfg_match (line = 없는 줄만 / none = 파일 그대로 전부)
# 실행 전 백업은 모듈의 backup 기능으로 mfo/backups/ 에 남긴다 (원복 기준)
# --check --diff 로 실행하면 장비를 바꾸지 않고 바뀔 줄만 보여 준다 (미리 보기)
# 저장(copy run start)은 우리가 바꾼 경우에만 (save_when: changed) — 팀원이 저장 안 한 설정까지 저장하지 않음
# 계정(username 줄)은 장비가 해시로 저장해 매번 달라 보이므로 설정 파일에서 빼고 user 모듈로 따로 넣는다 (멱등, 암호는 새로 만들 때만)
- name: 넣을 파일 확인
  ansible.builtin.stat:
    path: "{{ cfg_file }}"
  delegate_to: localhost
  vars:
    ansible_connection: local          # 플레이에서 network_cli 로 바꿔도 이 확인은 로컬에서
    ansible_python_interpreter: "{{ ansible_playbook_python }}"
  register: cfg_stat

- name: 계정 줄 분리 (설정 파일 → 계정 없는 사본)
  ansible.builtin.copy:
    dest: "{{ cfg_file }}.nouser"
    content: "{{ lookup('file', cfg_file) | regex_replace('(?m)^username .*\\n', '') }}"
    mode: "0644"
  delegate_to: localhost
  vars:
    ansible_connection: local
    ansible_python_interpreter: "{{ ansible_playbook_python }}"
  when: cfg_stat.stat.exists
  check_mode: false
  changed_when: false

- name: 계정 목록 읽기
  ansible.builtin.set_fact:
    mfo_nx_users: "{{ lookup('file', cfg_file) | regex_findall('(?m)^username (\\S+) password (\\S+) role (\\S+)') }}"
    mfo_eos_users: "{{ lookup('file', cfg_file) | regex_findall('(?m)^username (\\S+) privilege (\\d+) role (\\S+) secret (\\S+)') }}"
  when: cfg_stat.stat.exists

- name: Nexus 계정 (없을 때만 만듦)
  cisco.nxos.nxos_user:
    name: "{{ item[0] }}"
    configured_password: "{{ item[1] }}"
    role: "{{ item[2] }}"
    update_password: on_create
    state: present
  loop: "{{ mfo_nx_users }}"
  when: cfg_stat.stat.exists and ansible_network_os == 'cisco.nxos.nxos'
  register: user_nxos

- name: Arista 계정 (없을 때만 만듦)
  arista.eos.eos_user:
    name: "{{ item[0] }}"
    privilege: "{{ (item[1] | int) if (item[1] | int) > 1 else omit }}"   # 1 은 기본값이라 설정에 안 보임 → 넘기면 매번 "변경"
    role: "{{ item[2] }}"
    configured_password: "{{ item[3] }}"
    update_password: on_create
    state: present
  loop: "{{ mfo_eos_users }}"
  when: cfg_stat.stat.exists and ansible_network_os == 'arista.eos.eos'
  register: user_eos

- name: Nexus 설정 넣기
  cisco.nxos.nxos_config:
    src: "{{ cfg_file }}.nouser"
    match: "{{ cfg_match | default('line') }}"
    save_when: changed
    backup: true
    backup_options:
      dir_path: "{{ mfo_backup_dir }}/{{ inventory_hostname }}"
      filename: "{{ inventory_hostname }}_{{ mfo_stamp }}.cfg"
  when: cfg_stat.stat.exists and ansible_network_os == 'cisco.nxos.nxos'
  register: push_nxos
  changed_when: (push_nxos.commands | default([]) | length) > 0   # 백업만 쓰고 보낸 명령이 없으면 변경 아님

- name: Arista 설정 넣기
  arista.eos.eos_config:
    src: "{{ cfg_file }}.nouser"
    match: "{{ cfg_match | default('line') }}"
    save_when: changed
    backup: true
    backup_options:
      dir_path: "{{ mfo_backup_dir }}/{{ inventory_hostname }}"
      filename: "{{ inventory_hostname }}_{{ mfo_stamp }}.cfg"
  when: cfg_stat.stat.exists and ansible_network_os == 'arista.eos.eos'
  register: push_eos
  changed_when: (push_eos.commands | default([]) | length) > 0   # 백업만 쓰고 보낸 명령이 없으면 변경 아님

- name: 결과 모으기
  ansible.builtin.set_fact:
    mfo_changed: "{{ (push_nxos is changed) or (push_eos is changed) or (user_nxos is changed) or (user_eos is changed) }}"
    mfo_commands: "{{ (push_nxos.commands if push_nxos.commands is defined else []) + (push_eos.commands if push_eos.commands is defined else []) }}"

# 보낸(미리보기면 보낼) 명령을 장비별 파일로 — 사이트 컨트롤러가 작업 결과에 실어 중앙 콘솔에 보여 줌 (11/30)
- name: 보낸 명령 기록
  ansible.builtin.copy:
    dest: "{{ mfo_out }}/{{ inventory_hostname }}.cmds.json"
    content: "{{ mfo_commands | to_json }}"
    mode: "0644"
  delegate_to: localhost
  vars:
    ansible_connection: local
    ansible_python_interpreter: "{{ ansible_playbook_python }}"
  check_mode: false
  changed_when: false
  when: cfg_stat.stat.exists
```

### 5-2. log_change — 변경 기록

`mfo/ansible/tasks/log_change.yml` (27줄)

```yaml
# 변경 기록 — 누가, 언제, 무엇을, 어느 장비에, 어떤 정책 버전으로 (localhost 에서 한 번)
# 형식: 시각 \t 실행자 \t 작업 \t 미리보기여부 \t 대상 \t 바뀐 장비 \t 정책 git 커밋
- name: 정책 파일 git 커밋 확인
  ansible.builtin.command: git -C "{{ mfo_root }}" log -1 --format=%h -- policy inventory templates
  register: policy_rev
  changed_when: false
  failed_when: false
  check_mode: false

- name: 기록 폴더
  ansible.builtin.file:
    path: "{{ mfo_change_log | dirname }}"
    state: directory
    mode: "0755"
  check_mode: false

- name: 변경 기록 추가
  ansible.builtin.lineinfile:
    path: "{{ mfo_change_log }}"
    create: true
    mode: "0644"
    line: "{{ [now(fmt='%Y-%m-%d %H:%M:%S'), mfo_operator, mfo_job, ('미리보기' if ansible_check_mode else '적용'),
               (ansible_limit | default('전체')), (mfo_changed_hosts | default([]) | join(',') or '-'),
               (policy_rev.stdout | default('-') or '-')] | join('\t') }}"
    insertafter: EOF
  check_mode: false
```

---

## 6. 플레이북 밖에서 도는 것 (참고)

| 영역 | 방식 |
|---|---|
| 템플릿 변환 · 정책 검사 | 파이썬 + Jinja2 (`mfo/tools/render.py`, `mfo/lib/policy.py`) — 플레이북 Play 1 이 부름 |
| 웹 콘솔 · 드리프트 비교 · 자동 점검 | 파이썬 (`mfo/console/console.py`, `mfo/lib/devconf.py`) |
| 사이트 컨트롤러 · ZTP | 파이썬 (`mfo/site/site_api.py`, `ztp.py`) — 플레이북을 실행하는 쪽 |
| Zabbix 구성 | 파이썬 → Zabbix API (`mgmt/zabbix/`) |
| 장비 API 감시 | JavaScript (Zabbix Script 항목) |
| 관리 라우터 · 관리 서버 · Day-0 | 콘솔 스크립트 · 셸 · 손 입력 (관리망이 생기기 전 단계) |
