#!/bin/bash
# 시연 녹화용 (8-6 진짜 APIC): 정책 파일 → APIC 객체 → 리프 배치 → zoning rule → 삭제
# 단계마다 Enter. 암호는 APIC_PASS 환경 변수 또는 실행 중 입력 (화면에 안 보임)
#   bash tools/apic_demo.sh
cd "$(dirname "$0")/.." || exit 1
PY=/opt/homebrew/opt/ansible/libexec/bin/python
export APIC_URL=${APIC_URL:-https://sandboxapicdc.cisco.com} APIC_USER=${APIC_USER:-admin}
if [ -z "$APIC_PASS" ]; then read -rsp "APIC 암호: " APIC_PASS; echo; export APIC_PASS; fi
B=$'\e[1;36m'; N=$'\e[0m'
step() { echo; echo "${B}━━ $1 ━━${N}"; }
# DEMO_AUTO=초: Enter 대신 그만큼 쉼 (자동 녹화). DEMO_SYNC=폴더: sync 지점에서 <이름>.done 을 쓰고 <이름>.go 를 기다림
wait_() { if [ -n "$DEMO_AUTO" ]; then sleep "$DEMO_AUTO"; else read -rp $'\n[Enter] 다음 → '; fi; }
sync_() { [ -z "$DEMO_SYNC" ] && return; touch "$DEMO_SYNC/$1.done"; while [ ! -f "$DEMO_SYNC/$1.go" ]; do sleep 0.3; done; }

clear 2>/dev/null
step "① 정책 파일 (policy/aci.yml) — TN-3TIER: EPG 3개 · 계약 3개, 기본 차단"
sed -n '/^  TN-3TIER:/,/any-icmp/p' policy/aci.yml | grep -vE "^\s*#"
wait_

step "② 같은 정책 → APIC 객체로 변환 (미리 보기)"
$PY tools/apic_push.py | tail -2 | head -1
wait_

step "③ 진짜 APIC(DevNet ACI Simulator)에 보내고, 다시 읽어 정책과 비교"
$PY tools/apic_push.py --apply
echo; echo "→ 브라우저: Tenants 에 LAB8-TN-3TIER · LAB8-TN-WEB · LAB8-TN-DAEHAN-PAY 생김"
wait_; sync_ s3

step "④ EPG 를 시뮬레이터 리프 101 · 102 에 배치 → APIC 가 계약을 리프 규칙(zoning rule)으로 만듦"
echo "(정적 경로 12개 · 접근 정책 생성, APIC 가 리프에 내려 보낼 때까지 약 20초)"
$PY tools/apic_deploy.py --apply >/dev/null 2>&1
grep -A12 "리프 101 zoning" out/apic_rules.md | grep -E "^\| (VRF|---|LAB8-TN-3TIER)"
wait_

step "⑤ 정책 계약 ↔ 리프 규칙 (정방향 · 역방향)"
sed -n '/## 정책 계약/,/## 해석/p' out/apic_rules.md | grep "^|"
wait_; sync_ s5

step "⑥ 정리: 리프 배치 · 접근 정책 · 테넌트 삭제"
$PY tools/apic_push.py --delete | tail -1
$PY tools/apic_deploy.py --delete 2>&1 | grep -vE "^  경로|건너뜀"
echo; echo "끝."
sync_ s6
