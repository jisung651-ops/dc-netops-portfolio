"""관리 링크 단절 시험 — 경로 우회 + Zabbix 알림을 한 번에 (11/30, 공유 세션 4 기준)

방법: 중앙 서버에서 Site A 서버로 fping 을 계속 보내 두고, MGMT-R-NOC e0/1 을 shutdown →
      경로 변화·손실 측정, Zabbix "Link down" 문제가 뜨기까지 걸린 시간 측정 → no shutdown → 복구·해제 시간 측정.
실행: tools 폴더에서  python reroute_test.py > 결과.txt     (Ansible 파이썬. push.py 의 Con 클래스를 읽어 씀)
"""
import sys, time, datetime, json, subprocess, paramiko
sys.argv = [sys.argv[0], 'x', '0', '/dev/null']
exec(open('push.py').read().split("name,port,cfg=")[0])

PORT_NOC = 30010          # 공유 세션 4 의 MGMT-R-NOC 콘솔 (세션 1 은 30001~30003)
ZBX = 'http://10.99.34.111/zabbix/api_jsonrpc.php'
TARGET = '10.255.1.10'    # Site A 서버
IFN = 'Ethernet0/1'
HOST = 'MGMT-R-NOC'

now = time.time
ts = lambda t=None: datetime.datetime.fromtimestamp(t or now()).strftime('%H:%M:%S')


def L(x):
    print(f'[{ts()}] {x}', flush=True)


def zcall(method, params, tok=None):
    h = ['-H', 'Content-Type: application/json-rpc']
    if tok:
        h += ['-H', f'Authorization: Bearer {tok}']
    b = json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1})
    return json.loads(subprocess.run(['curl', '-s', '-m', '10', *h, '-d', b, ZBX], capture_output=True, text=True).stdout)['result']


tok = zcall('user.login', {'username': 'Admin', 'password': 'CHANGE_ME'})
hostid = zcall('host.get', {'filter': {'host': [HOST]}, 'output': ['hostid']}, tok)[0]['hostid']


def linkdown():
    """NOC e0/1 의 Link down 트리거가 문제(value=1)인지, 언제 바뀌었는지"""
    r = zcall('trigger.get', {'hostids': hostid, 'output': ['description', 'value', 'lastchange', 'status'],
                              'search': {'description': 'Link down'}}, tok)
    r = [x for x in r if 'Et0/1' in x['description']]
    return (r[0]['value'] == '1', int(r[0]['lastchange']), r[0]['status']) if r else (None, 0, None)


srv = paramiko.SSHClient(); srv.set_missing_host_key_policy(paramiko.AutoAddPolicy())
srv.connect('10.99.34.111', username='ubuntu', password='CHANGE_ME', timeout=8, look_for_keys=False, allow_agent=False)


def sh(x):
    _, o, e = srv.exec_command(x)
    return o.read().decode() + e.read().decode()


n = Con(PORT_NOC); n.send(''); n.until(r'#\s*$', 60); n.send('terminal length 0'); n.read(1)


def cmd(x, w=2):
    n.buf = ''; n.send(x); n.read(w); return n.buf


out = {}
st, lc, ens = linkdown()
assert st is False and ens == '0', f'시작 전 Link down 트리거가 정상·활성이어야 함: {(st, ens)}'
sh('pkill fping; rm -f /tmp/fp.txt')
srv.exec_command(f'nohup fping -l -p 200 -D {TARGET} > /tmp/fp.txt 2>&1 &')
out['전_경로_NOC'] = cmd('show ip route 10.255.1.0 | i via|\\*')
out['전_mtr'] = sh(f'mtr -n -r -c 3 {TARGET}')
time.sleep(15)

L(f'MGMT-R-NOC {IFN} shutdown'); t_cut = now()
for x in ['configure terminal', f'interface {IFN}', 'shutdown', 'end']:
    cmd(x, 0.5)

t_alarm = lc_alarm = None
t_mtr = False
while now() - t_cut < 300:
    time.sleep(3)
    if not t_mtr and now() - t_cut > 15:
        out['단절_인터페이스'] = cmd(f'show ip interface brief | i {IFN}')
        out['단절_이웃_NOC'] = cmd('show ip ospf neighbor')
        out['단절_경로_NOC'] = cmd('show ip route 10.255.1.0 | i via|\\*')
        out['단절_mtr'] = sh(f'mtr -n -r -c 3 {TARGET}')
        t_mtr = True
    st, lc, ens = linkdown()
    if st:
        t_alarm, lc_alarm = now(), lc; L(f'Zabbix Link down 문제 발생 확인 (트리거 변경 시각 {ts(lc)})'); break
if t_alarm is None:
    L('5분 안에 Link down 이 뜨지 않음')
time.sleep(20)

L(f'MGMT-R-NOC {IFN} no shutdown'); t_up = now()
for x in ['configure terminal', f'interface {IFN}', 'no shutdown', 'end']:
    cmd(x, 0.5)

t_clear = lc_clear = None
while now() - t_up < 300:
    time.sleep(3)
    st, lc, ens = linkdown()
    if st is False:
        t_clear, lc_clear = now(), lc; L(f'Zabbix Link down 해제 확인 (트리거 변경 시각 {ts(lc)})'); break
time.sleep(30)
out['후_이웃_NOC'] = cmd('show ip ospf neighbor')
out['후_경로_NOC'] = cmd('show ip route 10.255.1.0 | i via|\\*')
out['후_mtr'] = sh(f'mtr -n -r -c 3 {TARGET}')
out['NOC_로그'] = cmd(f'show logging | i ADJCHG|UPDOWN.*{IFN}', 3)
out['Zabbix_proxy'] = ', '.join(f"{p['name']} 마지막접속 {int(now() - int(p['lastaccess']))}초 전"
                                for p in zcall('proxy.get', {'output': ['name', 'lastaccess']}, tok))
sh('pkill -INT fping'); time.sleep(1)
fp = sh('cat /tmp/fp.txt')

print('=' * 60)
print('CUT', ts(t_cut), 'UP', ts(t_up))
if t_alarm:
    print(f'알림 발생: 끊은 뒤 {lc_alarm - t_cut:.0f}초 (Zabbix 트리거 변경 시각 기준, 확인은 {t_alarm - t_cut:.0f}초)')
if t_clear:
    print(f'알림 해제: 복구 뒤 {lc_clear - t_up:.0f}초 (Zabbix 트리거 변경 시각 기준, 확인은 {t_clear - t_up:.0f}초)')
for k, v in out.items():
    print('=====', k); print(v.strip())

import re
ev = []
for l in fp.splitlines():
    m = re.match(r'^\[(\d+\.\d+)\] \S+ : \[(\d+)\], (.*)', l)
    if m:
        ev.append((float(m.group(1)), 'timed out' not in m.group(3), int(m.group(2))))
runs, cur = [], None
for t, ok, seq in ev:
    if not ok:
        if cur is None: cur = [seq, seq, t, t]
        else: cur[1] = seq; cur[3] = t
    elif cur:
        runs.append(cur); cur = None
if cur: runs.append(cur)
print('===== fping 요약')
print(f'보낸 {len(ev)}개, 받은 {sum(1 for e in ev if e[1])}개')
for a, b, t1, t2 in runs:
    print(f'연속 손실 seq {a}-{b} ({b - a + 1}개 x 0.2s = {(b - a + 1) * 0.2:.1f}s), {ts(t1)} ~ {ts(t2)}')
if not runs:
    print('손실 없음')
