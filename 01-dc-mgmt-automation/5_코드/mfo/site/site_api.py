#!/usr/bin/env python3
"""MFO 사이트 컨트롤러 — 중앙의 지시를 받아 자기 사이트 장비에만 Ansible 실행 (표준 라이브러리만)

설계: 관리망_구성도_초안 6장 — 중앙은 "어떤 정책 버전을 배포하라"고 지시만, 실행은 사이트 컨트롤러.
위치: 사이트 서버 /opt/mfo/site/site_api.py, systemd mfo-site (계정 ubuntu)
설정 (/etc/mfo/site.env): MFO_SITE=A|B, MFO_LISTEN=관리 IP, MFO_PORT=8443, MFO_TOKEN_FILE, MFO_CERT, MFO_KEY

API (모두 헤더 'Authorization: Bearer <토큰>' 필요, HTTPS 자체 서명)
  GET  /status            사이트, 사본 커밋, 실행 중 작업, 마지막 작업
  POST /jobs              {"playbook": "01_mgmt_baseline", "check": true, "commit": "abc1234"(선택, 없으면 최신),
                           "devices": ["B-LF-1"](선택, 없으면 사이트 전체), "old_commit": "..."(회수 때만), "operator": "이름"}
                          → 202 {"id": ...}   한 번에 하나만 (실행 중이면 409)
  GET  /jobs/<id>         상태(running/done/failed), 장비별 결과(ok/changed/failed/unreachable), 로그 끝부분
  GET  /jobs/<id>/log     전체 로그 (text)
백업: 작업이 끝나면 장비별 최신 백업(배포 직전 running-config)을 중앙 git(backups.git, 브랜치 site-A/site-B)에 올림
      → 중앙에서 장비 설정 변화 이력을 git 으로 봄 (원복 기준, OPS-01). 내용이 같으면 올리지 않음
검사: 플레이북은 허용 목록만, 장비는 자기 사이트 그룹(site_a/site_b)에 있는 것만 (다른 사이트 장비는 403)
ZTP (12/01, ztp.py): 장비용 HTTP 8081 을 같이 띄움. 관리 API (토큰)
  GET  /ztp               ZTP 장비 상태·후보(장비 목록 ztp: pending)·DHCP 임대
  POST /ztp/approve       {"mac", "name", "config", "operator"}  승인 — 중앙이 만든 설정을 장비에 줄 준비
  POST /ztp/mark          {"mac", "state": "joined" | "note": "..."}  중앙이 Day-1·Zabbix 끝낸 뒤 합류 표시
  POST /ztp/forget        {"mac"}  목록에서 지우기
  ZTP 후보 장비는 관리 기본 설정·점검·백업(00·01·04)만 허용, 합류(joined)하면 사이트 장비에 포함
"""
import datetime, json, os, re, secrets, ssl, subprocess, sys, threading, yaml
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ztp  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # /opt/mfo
SITE = os.environ.get('MFO_SITE', 'B').upper()
GROUP = f'site_{SITE.lower()}'
LISTEN = os.environ.get('MFO_LISTEN', '0.0.0.0')
PORT = int(os.environ.get('MFO_PORT', '8443'))
TOKEN = open(os.environ.get('MFO_TOKEN_FILE', '/etc/mfo/token')).read().strip()
JOBDIR = os.path.join(ROOT, 'logs', 'jobs')
PLAYBOOKS = {'00_precheck', '01_mgmt_baseline', '02_tenants_deploy', '03_tenants_reclaim', '04_backup'}
ZTP_PLAYBOOKS = {'00_precheck', '01_mgmt_baseline', '04_backup'}     # 합류 전 ZTP 후보에 허용
RETRY_PAT = re.compile(r'No existing session|timed out|Connection reset|Unable to connect', re.I)

lock = threading.Lock()
state = {'running': None, 'last': None}


def git(*a):
    try:
        r = subprocess.run(['git', '-C', ROOT, *a], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'git {" ".join(a)}: 30초 안에 응답 없음')
    if r.returncode:
        raise RuntimeError(f'git {" ".join(a)}: {r.stderr.strip()}')
    return r.stdout.strip()


def inventory():
    with open(os.path.join(ROOT, 'ansible', 'inventory.yml'), encoding='utf-8') as f:
        return yaml.safe_load(f)['all']['children']


def ztp_candidates():
    """장비 목록의 ztp: pending (인벤토리 그룹 ztp_<사이트>) → {이름: 관리 IP}"""
    ch = inventory()
    names = (ch.get(f'ztp_{SITE.lower()}') or {}).get('hosts') or {}
    out = {}
    for g in ('eos', 'nxos'):
        for n, hv in ((ch.get(g) or {}).get('hosts') or {}).items():
            if n in names:
                out[n] = (hv or {}).get('ansible_host')
    return out


def site_devices():
    """사이트 장비 = 사이트 그룹 + ZTP 로 합류(joined)한 후보"""
    base = set((inventory()[GROUP].get('hosts') or {}).keys())
    return sorted(base | (set(ztp.joined_names()) & set(ztp_candidates())))


def recap(text):
    """PLAY RECAP 줄 → {장비: {ok, changed, unreachable, failed}} (마지막 RECAP 기준)"""
    out = {}
    for m in re.finditer(r'^(\S+)\s+:\s+ok=(\d+)\s+changed=(\d+)\s+unreachable=(\d+)\s+failed=(\d+)', text, re.M):
        out[m.group(1)] = {k: int(v) for k, v in zip(('ok', 'changed', 'unreachable', 'failed'), m.groups()[1:])}
    out.pop('localhost', None)
    return out


def play(job, devices, log):
    cmd = ['./run', 'play', job['playbook'], '--limit', ','.join(devices + ['localhost'])]
    if job['check']:
        cmd += ['--check', '--diff']
    if job.get('old_policy'):
        cmd += ['-e', f"old_policy={job['old_policy']}"]
    env = dict(os.environ, MFO_OPERATOR=job.get('operator') or 'central', ANSIBLE_FORCE_COLOR='0')
    with open(log, 'a', encoding='utf-8') as f:
        f.write(f"\n$ {' '.join(cmd)}\n"); f.flush()
        r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=1800)
    with open(log, encoding='utf-8') as f:
        return r.returncode, f.read()


BKDIR = '/opt/mfo-backups'
NOISE = re.compile(r'^(!Time:|!Running configuration last done at|! Command: show running-config|!Command: show running-config).*\n?', re.M)


def bgit(*a, check=True):
    try:
        r = subprocess.run(['git', '-C', BKDIR, *a], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        if check:
            raise RuntimeError(f'git {" ".join(a)}: 30초 안에 응답 없음')
        return subprocess.CompletedProcess(a, 124, '', 'timeout')
    if check and r.returncode:
        raise RuntimeError(f'git {" ".join(a)}: {r.stderr.strip()}')
    return r


def push_backups(job):
    """장비별 가장 최근 백업 → backups.git 브랜치 site-<사이트>/<장비>.cfg (시각 줄 제거, 바뀐 것만 커밋)"""
    br = f'site-{SITE}'
    if not os.path.isdir(os.path.join(BKDIR, '.git')):       # 빈 폴더(설치 때 만듦)에 처음 한 번
        r = subprocess.run(['git', 'clone', '-q', 'mfo-central:/srv/mfo/backups.git', BKDIR], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise RuntimeError(f'백업 저장소 clone: {r.stderr.strip()}')
    bgit('fetch', '-q', 'origin', check=False)
    if bgit('rev-parse', '--abbrev-ref', 'HEAD', check=False).stdout.strip() != br:
        if bgit('rev-parse', '--verify', '-q', f'origin/{br}', check=False).returncode == 0:
            bgit('checkout', '-q', '-B', br, f'origin/{br}')
        else:
            bgit('checkout', '-q', '--orphan', br)
    n = 0
    for dev in job['devices']:
        d = os.path.join(ROOT, 'backups', dev)
        files = sorted(f for f in os.listdir(d) if f.endswith('.cfg')) if os.path.isdir(d) else []
        if not files:
            continue
        with open(os.path.join(d, files[-1]), encoding='utf-8', errors='replace') as f:
            text = NOISE.sub('', f.read())
        with open(os.path.join(BKDIR, f'{dev}.cfg'), 'w', encoding='utf-8') as f:
            f.write(text)
        n += 1
    bgit('add', '-A')
    if bgit('diff', '--cached', '--quiet', check=False).returncode == 0:
        what = f'변경 없음 ({n}대 확인)'
    else:
        msg = f"{job['id']} {job['playbook']} {'미리보기' if job['check'] else '적용'} 직전 백업, 정책 {job.get('commit')}, 실행 {job.get('operator')}"
        bgit('-c', 'user.name=mfo-site-' + SITE, '-c', 'user.email=mfo@mgmt.lab', 'commit', '-q', '-m', msg)
        what = '새 백업 ' + bgit('rev-parse', '--short', 'HEAD').stdout.strip()
    # 중앙에 못 올린 백업이 있으면 같이 올림 (중앙 장애 동안 쌓인 것 포함). 실패하면 사이트에 남겨 둠
    if bgit('rev-parse', '--verify', '-q', 'HEAD', check=False).returncode:
        return what
    ahead = bgit('rev-list', '--count', f'origin/{br}..HEAD', check=False)
    pending = int(ahead.stdout.strip()) if ahead.returncode == 0 else int(bgit('rev-list', '--count', 'HEAD').stdout.strip())
    if not pending:
        return what
    r = bgit('push', '-q', 'origin', br, check=False)
    if r.returncode:
        return f'{what}, 중앙 전송 실패 — 사이트에 {pending}건 보관 (다음 작업 때 다시 전송)'
    bgit('fetch', '-q', 'origin', check=False)
    return f'{what}, 중앙 전송 {pending}건'


def worker(job):
    log = os.path.join(JOBDIR, f"{job['id']}.log")
    try:
        # 1) 정책 사본을 지시받은 버전으로 (중앙 원본에서 가져옴)
        #    중앙에 연결이 안 되면 가지고 있는 사본으로 진행 (중앙 장애 시 사이트 자율 운영, 설계 7장)
        try:
            git('fetch', '-q', 'origin', 'main')
            target = job.get('commit') or 'origin/main'
            job['source'] = '중앙 원본'
        except RuntimeError as e:
            target = job.get('commit') or 'HEAD'
            job['source'] = '로컬 사본 (중앙 연결 안 됨)'
            if subprocess.run(['git', '-C', ROOT, 'cat-file', '-e', f'{target}^{{commit}}']).returncode:
                raise RuntimeError(f'중앙 연결 안 됨, 지시받은 버전 {target} 이 로컬 사본에 없음') from e
        git('reset', '-q', '--hard', target)
        job['commit'] = git('rev-parse', '--short', 'HEAD')
        if job.get('old_commit'):
            old = os.path.join(JOBDIR, f"{job['id']}.old_tenants.yml")
            with open(old, 'w', encoding='utf-8') as f:
                f.write(git('show', f"{job['old_commit']}:policy/tenants.yml"))
            job['old_policy'] = old
        with open(log, 'w', encoding='utf-8') as f:
            f.write(f"사이트 {SITE} 작업 {job['id']} — {job['playbook']} {'미리보기' if job['check'] else '적용'}, 정책 {job['commit']} ({job['source']})\n")
        # 2) 실행 — 접속 실패만 난 장비는 한 번 더 (Nexus SSH 첫 접속이 가끔 끊김, 11/30)
        cmds_dir = os.path.join(ROOT, 'out', 'deploy')
        for dev in job['devices']:                       # 지난 작업의 명령 기록이 섞이지 않게
            try:
                os.remove(os.path.join(cmds_dir, f'{dev}.cmds.json'))
            except OSError:
                pass
        rc, text = play(job, job['devices'], log)
        res = recap(text)
        again = [d for d, v in res.items() if v['unreachable'] or (v['failed'] and RETRY_PAT.search(text))]
        if again:
            with open(log, 'a', encoding='utf-8') as f:
                f.write(f"\n# 접속 문제로 다시 실행: {', '.join(again)}\n")
            rc2, text2 = play(job, again, log)
            res.update(recap(text2.split('# 접속 문제로 다시 실행')[-1]))
            rc = 0 if not any(v['failed'] or v['unreachable'] for v in res.values()) else (rc2 or rc)
        job.update(rc=rc, result=res, changed=[d for d, v in res.items() if v['changed']])
        # 장비별 보낸(미리보기면 보낼) 명령 — push_config.yml 이 남긴 파일 (콘솔 미리보기 표시용)
        cmds = {}
        for dev in job['devices']:
            p = os.path.join(cmds_dir, f'{dev}.cmds.json')
            if os.path.exists(p):
                try:
                    with open(p, encoding='utf-8') as f:
                        cmds[dev] = json.load(f)
                except ValueError:
                    pass
        job['commands'] = cmds
        # 3) 백업을 중앙 git 으로 (실패해도 작업 결과는 그대로, 기록만)
        try:
            job['backup'] = push_backups(job)
        except Exception as e:
            job['backup'] = f'실패: {e}'
        job['state'] = 'done' if rc == 0 else 'failed'      # 백업까지 끝난 뒤에 "끝" (중앙이 이 값을 보고 결과를 가져감)
    except Exception as e:
        job.update(state='failed', error=str(e))
        with open(log, 'a', encoding='utf-8') as f:
            f.write(f'\n오류: {e}\n')
    job['finished'] = now()
    with open(os.path.join(JOBDIR, f"{job['id']}.json"), 'w', encoding='utf-8') as f:
        json.dump(job, f, ensure_ascii=False, indent=1)
    with lock:
        state['running'], state['last'] = None, job


def now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def load_job(jid):
    p = os.path.join(JOBDIR, f'{jid}.json')
    if state['running'] and state['running']['id'] == jid:
        return state['running']
    if re.fullmatch(r'[\w-]+', jid) and os.path.exists(p):
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    return None


class H(BaseHTTPRequestHandler):
    server_version = 'mfo-site/1'

    def reply(self, code, body, ctype='application/json'):
        data = body.encode() if isinstance(body, str) else json.dumps(body, ensure_ascii=False, indent=1).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authed(self):
        ok = secrets.compare_digest(self.headers.get('Authorization', ''), f'Bearer {TOKEN}')
        if not ok:
            self.reply(401, {'error': '토큰 없음 또는 틀림'})
        return ok

    def do_GET(self):
        if not self.authed():
            return
        p = self.path.rstrip('/')
        if p == '/status':
            with lock:
                return self.reply(200, {'site': SITE, 'commit': git('rev-parse', '--short', 'HEAD'),
                                        'devices': site_devices(), 'running': state['running'], 'last': state['last']})
        if p == '/ztp':
            return self.reply(200, ztp.admin_list(ztp_candidates()))
        m = re.fullmatch(r'/jobs/([\w-]+)(/log)?', p)
        if m:
            job = load_job(m.group(1))
            if not job:
                return self.reply(404, {'error': '작업 없음'})
            log = os.path.join(JOBDIR, f"{job['id']}.log")
            text = open(log, encoding='utf-8').read() if os.path.exists(log) else ''
            if m.group(2):
                return self.reply(200, text, 'text/plain')
            return self.reply(200, dict(job, log_tail=text[-3000:]))
        self.reply(404, {'error': '없는 주소'})

    def do_POST(self):
        if not self.authed():
            return
        p = self.path.rstrip('/')
        if p not in ('/jobs', '/ztp/approve', '/ztp/mark', '/ztp/forget'):
            return self.reply(404, {'error': '없는 주소'})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
        except ValueError:
            return self.reply(400, {'error': 'JSON 형식 아님'})
        if p.startswith('/ztp/'):
            try:
                if p == '/ztp/approve':
                    return self.reply(200, ztp.admin_approve(req, ztp_candidates(), str(req.get('operator') or 'central')[:40]))
                return self.reply(200, (ztp.admin_mark if p == '/ztp/mark' else ztp.admin_forget)(req))
            except ValueError as e:
                return self.reply(400, {'error': str(e)})
        pb = str(req.get('playbook', '')).removesuffix('.yml')
        if pb not in PLAYBOOKS:
            return self.reply(400, {'error': f'허용 안 된 플레이북: {pb}', 'allowed': sorted(PLAYBOOKS)})
        mine = site_devices()
        devs = req.get('devices') or mine
        allowed = set(mine) | (set(ztp_candidates()) if pb in ZTP_PLAYBOOKS else set())
        other = [d for d in devs if d not in allowed]
        if other:
            return self.reply(403, {'error': f'사이트 {SITE} 장비가 아님 — 거부', 'devices': other})
        if pb == '03_tenants_reclaim' and not req.get('old_commit'):
            return self.reply(400, {'error': '회수는 old_commit(이전 정책 커밋)이 필요'})
        for k in ('commit', 'old_commit'):
            if req.get(k) and not re.fullmatch(r'[0-9a-f]{4,40}', str(req[k])):
                return self.reply(400, {'error': f'{k} 형식 틀림'})
        with lock:
            if state['running']:
                return self.reply(409, {'error': '다른 작업 실행 중', 'running': state['running']['id']})
            job = {'id': datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + f'-{SITE}', 'site': SITE,
                   'playbook': pb, 'check': bool(req.get('check', True)), 'devices': devs,
                   'commit': req.get('commit'), 'old_commit': req.get('old_commit'),
                   'operator': str(req.get('operator') or 'central')[:40], 'state': 'running', 'started': now()}
            state['running'] = job
        threading.Thread(target=worker, args=(job,), daemon=True).start()
        self.reply(202, {'id': job['id'], 'state': 'running'})

    def log_message(self, fmt, *a):
        print(f'{self.client_address[0]} {fmt % a}', flush=True)


def main():
    os.makedirs(JOBDIR, exist_ok=True)
    srv = ThreadingHTTPServer((LISTEN, PORT), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(os.environ.get('MFO_CERT', '/etc/mfo/site.crt'), os.environ.get('MFO_KEY', '/etc/mfo/site.key'))
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    ztp.start(LISTEN)
    print(f'MFO 사이트 컨트롤러 {SITE} — https://{LISTEN}:{PORT} (장비 {len(site_devices())}대)', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
