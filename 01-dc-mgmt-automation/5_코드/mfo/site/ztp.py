#!/usr/bin/env python3
"""MFO ZTP — 새 Arista 장비 자동 합류 (사이트 서버, site_api.py 가 같이 띄움. 표준 라이브러리만)

흐름 (12/01 결정: 승인 방식)
  1. 새 장비(설정 없음) 전원 → EOS ZTP 가 Management1 로 DHCP 요청
  2. 사이트 서버 dnsmasq(풀 .200~.209)가 임시 IP + 부트 파일 주소(option 67) = http://<사이트 관리 IP>:8081/ztp/bootstrap
  3. 장비가 bootstrap 스크립트를 받아 실행 → /ztp/hello 로 MAC·모델·버전 알림 → 콘솔에 "승인 대기"
  4. 콘솔에서 이름(장비 목록의 ztp: pending 후보)을 골라 승인 → 중앙이 설정을 만들어 /ztp/approve 로 보냄
  5. 장비가 10초마다 /ztp/config 확인 → 설정을 받으면 startup-config 로 저장, /ztp/done → 재부팅
  6. 사이트 서버가 관리 IP:22 응답을 보면 "관리 연결" → 중앙이 Day-1(01_mgmt_baseline)·Zabbix 등록 → "합류"
상태 파일: /var/lib/mfo-ztp/state.json (MAC 별). 합류(joined)한 장비는 사이트 장비 목록에 포함됨 (site_api.site_devices)
장비 쪽 주소(8081, HTTP, 인증 없음)는 관리 존에서만 열림 (ufw). 관리용 조회·승인은 site_api 의 HTTPS+토큰으로만.
"""
import datetime, json, os, re, socket, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

STATE_FILE = os.environ.get('MFO_ZTP_STATE', '/var/lib/mfo-ztp/state.json')
LEASES = os.environ.get('MFO_ZTP_LEASES', '/var/lib/misc/dnsmasq.leases')
PORT = int(os.environ.get('MFO_ZTP_PORT', '8081'))
ONLINE_TIMEOUT = 20 * 60          # 설정 전달 뒤 이 시간 안에 SSH 가 안 열리면 "응답 없음"
MAC_RE = re.compile(r'^[0-9a-f]{2}(:[0-9a-f]{2}){5}$')
STATE_KO = {'waiting': '승인 대기', 'approved': '승인 (설정 받기 대기)', 'config_sent': '설정 전달',
            'rebooting': '재부팅 중', 'online': '관리 연결', 'joined': '합류', 'no_response': '응답 없음'}

lock = threading.Lock()
db = {'devices': {}}


def now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def norm_mac(m):
    m = re.sub(r'[^0-9a-fA-F]', '', str(m or '')).lower()
    return ':'.join(m[i:i + 2] for i in range(0, 12, 2)) if len(m) == 12 else ''


def load():
    try:
        with open(STATE_FILE, encoding='utf-8') as f:
            db.update(json.load(f))
    except (OSError, ValueError):
        pass


def save():
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(db, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def event(e, text):
    e.setdefault('log', []).append(f'{now()[11:]} {text}')
    e['log'] = e['log'][-30:]


def set_state(e, st, text=None):
    e['state'], e['changed'] = st, now()
    event(e, text or STATE_KO.get(st, st))


def leases():
    """dnsmasq 임대 목록 → {mac: {ip, expires, hostname}}"""
    out = {}
    try:
        with open(LEASES) as f:
            for l in f:
                c = l.split()
                if len(c) >= 4:
                    out[norm_mac(c[1])] = {'ip': c[2], 'expires': datetime.datetime.fromtimestamp(int(c[0])).strftime('%H:%M:%S'),
                                           'hostname': c[3] if c[3] != '*' else ''}
    except (OSError, ValueError):
        pass
    return out


def joined_names():
    with lock:
        return sorted(e['name'] for e in db['devices'].values() if e.get('state') == 'joined' and e.get('name'))


# ------------------------------------------------------------ 관리 기능 (site_api 가 토큰 확인 뒤 부름)
def admin_list(candidates):
    """candidates: {이름: 관리 IP} (장비 목록의 ztp: pending)"""
    with lock:
        devs = [dict(e, log=e.get('log', [])[-12:], config=None, has_config=bool(e.get('config')))
                for e in db['devices'].values()]
    ls = leases()
    for d in devs:
        d['lease'] = ls.get(d['mac'])
    used = {e['name'] for e in devs if e.get('name')}
    return {'devices': sorted(devs, key=lambda d: d.get('first_seen', '')),
            'candidates': [{'name': n, 'mgmt_ip': ip, 'used': n in used} for n, ip in sorted(candidates.items())],
            'leases': [dict(v, mac=k) for k, v in ls.items()], 'states': STATE_KO, 'port': PORT}


def admin_approve(req, candidates, operator):
    mac, name, cfg = norm_mac(req.get('mac')), str(req.get('name', '')), str(req.get('config') or '')
    if name not in candidates:
        raise ValueError(f'ZTP 후보가 아님: {name} (장비 목록에 ztp: pending 으로 있어야 함)')
    if not cfg.strip() or len(cfg) > 200_000:
        raise ValueError('설정 내용이 비었거나 너무 큼')
    with lock:
        e = db['devices'].get(mac)
        if not e:
            raise ValueError('없는 장비 (MAC)')
        other = [x['mac'] for x in db['devices'].values() if x.get('name') == name and x['mac'] != mac]
        if other:
            raise ValueError(f'{name} 은 다른 장비({other[0]})에 이미 배정됨 — 그 줄을 지운 뒤 다시')
        e.update(name=name, mgmt_ip=candidates[name], config=cfg, approved_by=operator, approved=now())
        set_state(e, 'approved', f'승인 → {name} ({candidates[name]}), 실행 {operator}')
        save()
        return {k: e.get(k) for k in ('mac', 'name', 'mgmt_ip', 'state')}


def admin_mark(req):
    """중앙이 Day-1·Zabbix 등록을 끝내고 합류 표시 (state=joined), 또는 실패 기록 (note 만)"""
    mac = norm_mac(req.get('mac'))
    with lock:
        e = db['devices'].get(mac)
        if not e:
            raise ValueError('없는 장비 (MAC)')
        if req.get('state') == 'joined':
            if e.get('state') not in ('online', 'joined'):
                raise ValueError('관리 연결 전에는 합류 표시를 할 수 없음')
            set_state(e, 'joined', req.get('note') or '합류 (Day-1·Zabbix 등록 끝)')
        elif req.get('note'):
            event(e, str(req['note'])[:200])
        save()
        return {'mac': mac, 'state': e['state']}


def admin_forget(req):
    mac = norm_mac(req.get('mac'))
    with lock:
        if not db['devices'].pop(mac, None):
            raise ValueError('없는 장비 (MAC)')
        save()
    return {'mac': mac, 'removed': True}


# ------------------------------------------------------------ 관리 연결 확인
def watcher():
    while True:
        time.sleep(10)
        with lock:
            todo = [(e['mac'], e['mgmt_ip']) for e in db['devices'].values()
                    if e.get('state') in ('config_sent', 'rebooting', 'no_response') and e.get('mgmt_ip')]
        for mac, ip in todo:
            try:
                socket.create_connection((ip, 22), timeout=3).close()
                up = True
            except OSError:
                up = False
            with lock:
                e = db['devices'].get(mac)
                if not e:
                    continue
                if up:
                    set_state(e, 'online', f'관리 연결 — {ip}:22 응답')
                    save()
                elif e['state'] != 'no_response':
                    t = datetime.datetime.strptime(e.get('changed', now()), '%Y-%m-%d %H:%M:%S')
                    if (datetime.datetime.now() - t).total_seconds() > ONLINE_TIMEOUT:
                        set_state(e, 'no_response', f'{ONLINE_TIMEOUT // 60}분 동안 {ip}:22 응답 없음 (계속 확인)')
                        save()


# ------------------------------------------------------------ 장비가 받아 가는 스크립트 (EOS ZTP 가 실행)
BOOTSTRAP = r'''#!/usr/bin/env python3
# MFO ZTP bootstrap for Arista EOS - served by MFO site server (generated, do not edit)
import json, subprocess, sys, time, urllib.error, urllib.request
BASE = '__BASE__'

def mgmt_mac():
    for n in ('ma1', 'mgmt1', 'eth0'):
        try:
            return open('/sys/class/net/%s/address' % n).read().strip().lower()
        except OSError:
            pass
    return ''

def version():
    try:
        return json.loads(subprocess.check_output(['FastCli', '-p', '15', '-c', 'show version | json'], timeout=90))
    except Exception as e:
        return {'error': str(e)}

def call(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status, r.read().decode()

mac, v = mgmt_mac(), version()
info = {'mac': mac, 'system_mac': v.get('systemMacAddress', ''), 'serial': v.get('serialNumber', ''),
        'model': v.get('modelName', ''), 'version': v.get('version', ''), 'error': v.get('error', '')}
print('MFO ZTP: hello %s' % info, flush=True)
said, end = False, time.time() + 3600
while time.time() < end:
    try:
        if not said:
            call('/ztp/hello', info)
            said = True
        code, text = call('/ztp/config?mac=' + mac)
        if code == 200 and text.strip():
            with open('/mnt/flash/startup-config', 'w') as f:
                f.write(text)
            try:
                call('/ztp/done', {'mac': mac})
            except Exception:
                pass
            print('MFO ZTP: startup-config saved, reboot', flush=True)
            sys.exit(0)
        print('MFO ZTP: waiting for approval in MFO console', flush=True)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            said = False
        print('MFO ZTP: server %s' % e.code, flush=True)
    except Exception as e:
        print('MFO ZTP: retry (%s)' % e, flush=True)
    time.sleep(10)
sys.exit(1)
'''


class DevH(BaseHTTPRequestHandler):
    server_version = 'mfo-ztp/1'
    base = ''

    def reply(self, code, body=b'', ctype='text/plain'):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 10_000:
            raise ValueError('too big')
        return json.loads(self.rfile.read(n) or b'{}')

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/ztp/bootstrap':
            return self.reply(200, BOOTSTRAP.replace('__BASE__', self.base), 'text/x-python')
        if u.path == '/ztp/config':
            mac = norm_mac((parse_qs(u.query).get('mac') or [''])[0])
            with lock:
                e = db['devices'].get(mac)
                if not e:
                    return self.reply(404, 'unknown')
                e['last_seen'], e['ip'] = now(), self.client_address[0]
                if e.get('state') in ('approved', 'config_sent') and e.get('config'):
                    if e['state'] == 'approved':
                        set_state(e, 'config_sent', f'설정 전달 ({len(e["config"].splitlines())}줄) → {self.client_address[0]}')
                        save()
                    return self.reply(200, e['config'])
            return self.reply(204)
        self.reply(404, 'not found')

    def do_POST(self):
        u = urlparse(self.path)
        try:
            b = self.body()
        except ValueError:
            return self.reply(400, 'bad json')
        mac = norm_mac(b.get('mac'))
        if not MAC_RE.match(mac):
            return self.reply(400, 'bad mac')
        with lock:
            e = db['devices'].get(mac)
            if u.path == '/ztp/hello':
                info = {k: str(b.get(k) or '')[:80] for k in ('system_mac', 'serial', 'model', 'version', 'error')}
                if not e:
                    e = db['devices'][mac] = {'mac': mac, 'first_seen': now()}
                    set_state(e, 'waiting', f'새 장비 요청 {info["model"]} {info["version"]} ({self.client_address[0]})')
                elif e.get('state') in ('online', 'joined', 'rebooting', 'no_response'):
                    # 합류했던 장비가 설정 없이 다시 ZTP — 초기화된 것. 승인부터 다시
                    for k in ('name', 'mgmt_ip', 'config', 'approved', 'approved_by'):
                        e.pop(k, None)
                    set_state(e, 'waiting', '설정 없이 다시 ZTP 요청 (장비 초기화) — 다시 승인 필요')
                e.update(info, ip=self.client_address[0], last_seen=now())
                save()
                return self.reply(200, 'ok')
            if u.path == '/ztp/done':
                if not e:
                    return self.reply(404, 'unknown')
                set_state(e, 'rebooting', '장비가 startup-config 저장 → 재부팅')
                save()
                return self.reply(200, 'ok')
        self.reply(404, 'not found')

    def log_message(self, fmt, *a):
        print(f'ztp {self.client_address[0]} {fmt % a}', flush=True)


def start(listen):
    """site_api.main() 에서 부름 — 장비용 HTTP(8081) + 관리 연결 확인"""
    load()
    DevH.base = f'http://{listen}:{PORT}'
    srv = ThreadingHTTPServer((listen, PORT), DevH)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()
    print(f'ZTP 장비용 주소 http://{listen}:{PORT}/ztp/bootstrap (상태 {STATE_FILE})', flush=True)
