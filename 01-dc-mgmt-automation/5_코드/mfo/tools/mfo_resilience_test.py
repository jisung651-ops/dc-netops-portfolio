"""MFO 중앙 지시 시험 3종 (11/30) — 맥에서 실행, 출력은 그대로 결과 원본으로 저장
  시험 1  중앙 정상: 중앙 지시 → 사이트 B 실행 → 결과·백업 회수
  시험 2  중앙 ↔ 사이트 B MFO 통신 차단 (8443·git 22만, Zabbix는 그대로):
          중앙에서 지시 실패 확인 → 사이트 B 로컬 모드로 직접 실행 → 차단 해제 → 밀린 백업이 중앙에 올라가는지
  시험 3  관리 링크 단절 (MGMT-R-NOC e0/2 = NOC–B): 우회 경로(NOC→A→B)로 지시가 도달하는지
실행: mfo/tools 폴더에서  python mfo_resilience_test.py > 결과.txt
      (콘솔 도구는 mgmt/routers/tools/push.py 의 Con 클래스 사용)
"""
import datetime, os, sys, time
import paramiko

ONLY = set(sys.argv[1:])        # 예: python mfo_resilience_test.py 2  → 시험 2만
ROUTER_TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../mgmt/routers/tools')
sys.argv = [sys.argv[0], 'x', '0', '/dev/null']
exec(open(os.path.join(ROUTER_TOOLS, 'push.py')).read().split("name,port,cfg=")[0])

PORT_NOC = 30010
DEVS = 'B-LF-1,B-SP-1'
OP = 'MFO_OPERATOR=operator'
RULES = [('INPUT', '-s 10.255.0.10 -p tcp --dport 8443'), ('OUTPUT', '-d 10.255.0.10 -p tcp --dport 22')]


def ts():
    return datetime.datetime.now().strftime('%H:%M:%S')


def L(x):
    print(f'\n[{ts()}] ##### {x}', flush=True)


def ssh(ip):
    c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(ip, username='ubuntu', password='CHANGE_ME', look_for_keys=False, allow_agent=False, timeout=10)
    return c


def sh(c, cmd, show=True):
    t0 = time.time()
    _, o, e = c.exec_command(cmd)
    out = (o.read().decode() + e.read().decode()).rstrip()
    if show:
        print(f'$ {cmd.replace(OP + " ", "")}\n{out}\n(걸린 시간 {time.time() - t0:.0f}초)', flush=True)
    return out


def sudo(c, cmd, show=True):
    return sh(c, f"echo 'CHANGE_ME' | sudo -S -p '' bash -c \"{cmd}\"", show)


CUT = {'on': False, 'con': None}
C = ssh('10.99.34.111')   # 중앙
B = ssh('10.99.34.113')   # 사이트 B


def block(on):
    for chain, m in RULES:
        rule = f'{chain} {m} -m comment --comment mfo-test -j DROP'
        sudo(B, f'iptables -C {rule} 2>/dev/null && iptables -D {rule}; ' + (f'iptables -I {rule}' if on else 'true'), show=False)
    sudo(B, 'systemctl stop mfo-test-unblock.timer 2>/dev/null; true', show=False)
    if on:   # 안전장치: 20분 뒤 자동 해제
        sudo(B, "systemd-run -q --unit mfo-test-unblock --on-active=20m /bin/sh -c "
                "'iptables -D INPUT -s 10.255.0.10 -p tcp --dport 8443 -m comment --comment mfo-test -j DROP; "
                "iptables -D OUTPUT -d 10.255.0.10 -p tcp --dport 22 -m comment --comment mfo-test -j DROP'", show=False)
    print(sudo(B, 'iptables -S | grep mfo-test || echo 차단 규칙 없음', show=False))


try:
    # ------------------------------------------------------------ 1
  if not ONLY or '1' in ONLY:
    L('시험 1: 중앙 정상 — 중앙 지시 → 사이트 B 실행 → 결과·백업 회수')
    sh(C, 'mfo-central status')
    sh(C, f'{OP} mfo-central run 01_mgmt_baseline --devices {DEVS}')
    sh(C, 'mfo-central backups --site B -n 3')

    # ------------------------------------------------------------ 2
  if not ONLY or '2' in ONLY:
    L('시험 2: 중앙 ↔ 사이트 B MFO 통신 차단 (사이트 B에서 8443 들어옴·git 22 나감 DROP, Zabbix 10051 은 그대로)')
    block(True)
    sh(C, 'mfo-central status')
    sh(C, f'{OP} mfo-central run 01_mgmt_baseline --devices B-LF-1')
    L('시험 2-2: 사이트 B 서버에서 로컬 모드로 직접 실행')
    sh(B, 'mfo-central status')
    sh(B, f'{OP} mfo-central run 01_mgmt_baseline --devices {DEVS}')
    sh(B, 'cd /opt/mfo-backups && git log --oneline -n 3 && git status -sb | head -1')
    L('시험 2-3: 차단 해제 → 중앙에서 다시 지시 (밀린 백업 전송 확인)')
    block(False)
    sh(C, 'mfo-central status')
    sh(C, f'{OP} mfo-central run 01_mgmt_baseline --devices B-LF-1')
    sh(C, 'mfo-central backups --site B -n 3')

    # ------------------------------------------------------------ 3
  if not ONLY or '3' in ONLY:
    L('시험 3: 관리 링크 단절 — MGMT-R-NOC e0/2 (NOC–B) shutdown')
    n = Con(PORT_NOC); n.send(''); n.until(r'#\s*$', 60); n.send('terminal length 0'); n.read(1)

    def cmd(x, w=2):
        n.buf = ''; n.send(x); n.read(w); return n.buf

    print(cmd('show ip route 10.255.2.0 | i via|\\*'))
    sh(C, 'mtr -n -r -c 3 10.255.2.10')
    t_cut = time.time(); CUT.update(on=True, con=cmd)
    for x in ['configure terminal', 'interface Ethernet0/2', 'shutdown', 'end']:
        cmd(x, 0.5)
    print(f'[{ts()}] e0/2 shutdown')
    time.sleep(15)
    print(cmd('show ip route 10.255.2.0 | i via|\\*'))
    sh(C, 'mtr -n -r -c 3 10.255.2.10')
    sh(C, f'{OP} mfo-central run 01_mgmt_baseline --devices {DEVS}')
    for x in ['configure terminal', 'interface Ethernet0/2', 'no shutdown', 'end']:
        cmd(x, 0.5)
    CUT['on'] = False
    print(f'[{ts()}] e0/2 no shutdown (단절 {time.time() - t_cut:.0f}초)')
    time.sleep(20)
    print(cmd('show ip ospf neighbor'))
    print(cmd('show ip route 10.255.2.0 | i via|\\*'))
    sh(C, 'mtr -n -r -c 3 10.255.2.10')
finally:
    if CUT['on']:          # 중간에 멈췄으면 링크를 반드시 되살림
        for x in ['configure terminal', 'interface Ethernet0/2', 'no shutdown', 'end']:
            CUT['con'](x, 0.5)
        print(f'[{ts()}] (정리) e0/2 no shutdown')
    block(False)
    print(f'\n[{ts()}] 끝 — 차단 규칙 정리 완료')
