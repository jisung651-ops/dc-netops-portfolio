#!/usr/bin/env python3
"""MFO 웹 콘솔 — 중앙 서버(MGMT-SRV-CENTRAL)에서 도는 관리 화면 (표준 라이브러리 + yaml·jinja2)

접속: http://10.99.34.111:8080 (강의실 망 NIC 에만 엶, 공인 IP·관리망에는 안 엶). 로그인 필요.
하는 일 (실행은 전부 사이트 컨트롤러 A·B 가 함 — 콘솔은 중앙 명령 mfo-central 과 같은 방식으로 지시만)
  개요        사이트 연결·정책 버전·점검 결과·최근 작업, 구성 그림
  테넌트      정책 테넌트 카드·번호 지도·장비 배치표, 테넌트 회수
  새 테넌트   입력 양식 → 번호 자동 계산(VNI·VLAN·RT·게이트웨이) → 정책에 추가(git 커밋)
  정책 편집   tenants.yml 편집 창, 검사, 저장(커밋), 버전 이력·비교
  배포        장비별 바뀔 줄(최신 백업 기준 중앙 계산) → 장비에서 미리보기(check) → 적용
  점검·가져오기 장비 설정 읽기(04_backup) → 정책과 비교(드리프트, Zabbix 로 건수 전송) → 장비 값을 정책에 반영
  백업·원복   장비별 설정 백업 이력·비교, 정책 버전 되돌리기(회수 03 → 배포 02)
  작업 기록   중앙 작업 기록(central_jobs.tsv, mfo-central 과 공용), 사이트 로그
  장비 SSH    개요 구성 그림의 장비 박스를 누르면 웹 터미널이 열림 — 중앙이 관리망으로 장비에 SSH (12/04, /ws/ssh)
  장비 증설(ZTP) 새 Arista 가 사이트 서버 ZTP 에 요청 → 승인(이름 선택, 설정 미리보기) → 장비가 설정 받고 재부팅
              → 관리 연결되면 자동으로 Day-1(01_mgmt_baseline) → Zabbix 등록(같은 역할 장비 복제) → 합류 표시 (12/01)
사용:
  console.py                  서버 실행 (환경 변수: MFO_CONSOLE_LISTEN, MFO_CONSOLE_PORT, MFO_CONSOLE_DATA, MFO_CONSOLE_USERS)
  console.py adduser 이름 [암호]   계정 추가·암호 변경 (암호를 안 주면 물어봄)
"""
import base64, datetime, difflib, fcntl, getpass, hashlib, json, mimetypes, os, pty, re, secrets, select, signal, socket, struct, subprocess, sys, termios, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                                   # /opt/mfo
for p in ('lib', 'tools', 'central'):
    sys.path.insert(0, os.path.join(ROOT, p))
import yaml                       # noqa: E402
import policy as P                # noqa: E402
import devconf as D               # noqa: E402
import baseline as BL             # noqa: E402  정책 기준선 (관리 · 사이트 간 · 언더레이, 12/02)
import health as HC               # noqa: E402  배포 전 · 후 상태 확인 (12/02)
import policy_edit as E           # noqa: E402
import render as R                # noqa: E402
import mfo_central as C           # noqa: E402

LISTEN = os.environ.get('MFO_CONSOLE_LISTEN', '127.0.0.1')
PORT = int(os.environ.get('MFO_CONSOLE_PORT', '8080'))
DATA = os.environ.get('MFO_CONSOLE_DATA', '/var/lib/mfo-console')
USERS = os.environ.get('MFO_CONSOLE_USERS', '/etc/mfo/console_users.json')
WORK = os.environ.get('MFO_CONSOLE_WORK', ROOT)                # 정책 git 작업 사본 (중앙 /opt/mfo, origin = /srv/mfo/mfo.git)
BACKUPS = os.environ.get('MFO_CONSOLE_BACKUPS', C.BACKUPS)     # 장비 설정 백업 저장소 (브랜치 site-A / site-B)
ZABBIX_URL = os.environ.get('MFO_ZABBIX_URL', 'http://10.99.34.111/zabbix')
ZBX = (os.environ.get('MFO_ZABBIX_SERVER', '127.0.0.1'), 10051)
ZBX_HOST, ZBX_KEY = 'MFO', 'mfo.drift.count'                  # mgmt/zabbix/zabbix.yml mfo_host · drift_item_key
ZBX_KEY_BKFAIL, ZBX_KEY_BKLIST = 'mfo.backup.failed', 'mfo.backup.failed.list'   # 자동 점검에서 설정을 못 읽은 장비 수·목록 (12/02)
ZBX_KEY_POST, ZBX_KEY_POSTLIST = 'mfo.postcheck.drop', 'mfo.postcheck.list'        # 배포 뒤 줄어든 상태 수·내용 (12/02)
ZBX_API = os.environ.get('MFO_ZABBIX_API', 'http://127.0.0.1/zabbix/api_jsonrpc.php')
ZBX_USER = os.environ.get('MFO_ZABBIX_USER', 'Admin')
ZBX_PASS = os.environ.get('MFO_ZABBIX_PASSWORD', 'CHANGE_ME')
DEV_PW = os.environ.get('MFO_DEVICE_PASSWORD', 'CHANGE_ME')
SRV_PW = os.environ.get('MFO_SERVER_PASSWORD', 'CHANGE_ME')       # 관리 서버 3대 ubuntu 계정 (웹 터미널용, 실습 전용)
POLICY = 'policy/tenants.yml'
INVENTORY = 'inventory/devices.yml'
SESSION_HOURS = 12
TENANT_PB = {'02_tenants_deploy', '03_tenants_reclaim'}

git_lock = threading.Lock()
job_lock = threading.Lock()
sessions = {}                     # 토큰 → {user, exp}
site_cache = {}                   # 사이트 → 상태 (10초마다 갱신)
active = {'job': None}


# =====================================================================
# 공통
# =====================================================================
def now(fmt='%Y-%m-%d %H:%M:%S'):
    return datetime.datetime.now().strftime(fmt)


def write_atomic(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, path)


def git(repo, *a, check=True, timeout=30):
    r = subprocess.run(['git', '-C', repo, *a], capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f'git {" ".join(a[:3])}: {r.stderr.strip() or r.stdout.strip()}')
    return r.stdout


def policy_text(rev=None):
    if rev:
        return git(WORK, 'show', f'{rev}:{POLICY}')
    with open(os.path.join(WORK, POLICY), encoding='utf-8') as f:
        return f.read()


def load_policy(rev=None):
    return yaml.safe_load(policy_text(rev))


def load_inv(all_devices=False):
    """장비 목록. ZTP 후보(ztp: pending)는 사이트가 합류를 알린 뒤에만 포함 (all_devices=True 면 전부)"""
    inv = P.annotate(P.load_yaml(os.path.join(WORK, INVENTORY)))
    if not all_devices:
        live = {n for v in site_cache.values() if v.get('ok') for n in v.get('devices') or []}
        inv['devices'] = [d for d in inv['devices'] if d.get('ztp') != 'pending' or d['name'] in live]
    return inv


def head():
    return git(WORK, 'rev-parse', '--short', 'HEAD').strip()


def evpn_sites(inv):
    """테넌트 배포·점검 대상 사이트 — 12/01 부터 전부 (F&L 사이트는 templates/nxos_fl.j2). 이름은 예전 그대로"""
    return list(inv['sites'])


def udiff(a, b, la='이전', lb='새 정책', n=2):
    return ''.join(difflib.unified_diff(a.splitlines(True), b.splitlines(True), la, lb, n=n))


# =====================================================================
# 계정·세션
# =====================================================================
def load_users():
    try:
        with open(USERS, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), 120000).hex()


def check_login(user, pw):
    u = load_users().get(user)
    return bool(u) and secrets.compare_digest(u['hash'], pw_hash(pw, u['salt']))


def adduser(name, pw):
    users = load_users()
    salt = secrets.token_hex(16)
    users[name] = {'salt': salt, 'hash': pw_hash(pw, salt), 'created': now()}
    write_atomic(USERS, json.dumps(users, ensure_ascii=False, indent=1))
    os.chmod(USERS, 0o600)


# =====================================================================
# 정책 저장 (git 커밋 → 중앙 원본에 올림)
# =====================================================================
def check_text(text):
    try:
        pol = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return None, [f'YAML 문법 오류: {e}'], []
    errs, warns = P.validate(pol)
    return pol, errs, warns


def need_reason(b):
    """변경 사유 (12/02) — 장비 적용 · 정책 변경은 필수. 티켓 번호나 이유 한 줄. 작업 기록 · git 커밋 · 중앙 로그에 남음"""
    r = ' '.join(str(b.get('reason') or '').split())[:100]
    if not r:
        raise ValueError('변경 사유를 넣으세요 (티켓 번호 · 이유 한 줄)')
    return r


def commit_policy(text, msg, user, reason=''):
    pol, errs, _ = check_text(text)
    if errs:
        raise ValueError('정책 검사 오류: ' + ' / '.join(errs[:5]))
    with git_lock:
        git(WORK, 'pull', '-q', '--ff-only', 'origin', 'main', check=False, timeout=60)
        if policy_text() == text:
            raise ValueError('바뀐 내용 없음')
        old = head()
        write_atomic(os.path.join(WORK, POLICY), text)
        git(WORK, 'add', POLICY)
        git(WORK, '-c', f'user.name={user}', '-c', f'user.email={user}@mfo-console', 'commit', '-q', '-m',
            f'콘솔: {msg} ({user})' + (f'\n\n변경 사유: {reason}' if reason else ''))
        r = subprocess.run(['git', '-C', WORK, 'push', '-q', 'origin', 'HEAD:main'], capture_output=True, text=True, timeout=60)
        if r.returncode:
            git(WORK, 'reset', '-q', '--hard', old)
            raise RuntimeError(f'중앙 원본에 올리지 못함: {r.stderr.strip()}')
        return {'commit': head(), 'old_commit': old}


def policy_history(n=30):
    out = git(WORK, 'log', f'-n{n}', '--format=%h\x1f%ad\x1f%an\x1f%s', '--date=format:%m/%d %H:%M', '--', POLICY)
    rows = []
    for l in out.splitlines():
        h, d, a, s = l.split('\x1f')
        rows.append({'commit': h, 'date': d, 'author': a, 'subject': s})
    return rows


# =====================================================================
# 설정 생성 · 미리보기 계산 (장비에 붙지 않고 최신 백업 기준)
# =====================================================================
_env = None


def render_dev(pol, inv, d, old=None, full=None):
    """full = 장비에 있어야 할 전체 정책 (F&L 피어링크·STP VLAN 줄은 전체 목록 한 줄이라, 일부 테넌트만 만들 때도 전체가 필요)"""
    global _env
    _env = _env or R.env()
    if old is not None:
        vrfs, nets = P.removed(old, pol, d)
        flt = P.removed_filters(old, pol, d)
        if not vrfs and not nets and not flt:
            return ''
        tpl = P.template_name(d, delete=True)
    else:
        vrfs, nets = P.placement(pol, d)
        flt = P.evpn_filters(pol, d)
        if not vrfs and not nets and not flt:
            return ''
        tpl = P.template_name(d)
    allnets = P.placement(full or pol, d)[1]
    text = _env.get_template(tpl).render(**R.tenant_ctx(inv, d, pol['defaults'], vrfs, nets, all_networks=allnets, filters=flt))
    return '\n'.join(l for l in text.splitlines() if l.strip() and not l.lstrip().startswith('!')) + '\n'


def latest_backup(d):
    br = f"site-{d['site']}"
    meta = git(BACKUPS, 'log', '-1', '--format=%h\x1f%ad', '--date=format:%m/%d %H:%M', br, '--', f"{d['name']}.cfg", check=False).strip()
    if not meta:
        return None
    rev, date = meta.split('\x1f')
    return {'rev': rev, 'date': date, 'text': git(BACKUPS, 'show', f"{br}:{d['name']}.cfg", check=False)}


def preview(pol, inv, old=None):
    """장비별 넣을(회수면 지울) 줄 — 최신 백업과 비교 (Ansible match: line 과 같은 방식)"""
    sites = evpn_sites(inv)
    out = []
    for d in inv['devices']:
        if d['site'] not in sites or d['role'] not in P.TENANT_ROLES:
            continue
        cfg = render_dev(pol, inv, d, old)
        bk = latest_backup(d)
        if not cfg:
            lines = []
        elif old is not None or not bk:
            lines = [['+', l] for l in cfg.splitlines()]
        else:
            lines = [list(x) for x in D.missing_lines(cfg, bk['text'])]
        out.append({'device': d['name'], 'site': d['site'], 'role': d['role'], 'platform': d['platform'],
                    'backup': bk and {'rev': bk['rev'], 'date': bk['date']}, 'config': cfg,
                    'lines': lines, 'adds': sum(1 for m, _ in lines if m == '+')})
    return out


def placement_table(pol, inv):
    sites = evpn_sites(inv)
    devs = [d for d in inv['devices']]
    rows = []
    for t in pol.get('tenants') or []:
        cells = {}
        for d in devs:
            v, _ = P.placement({'tenants': [t], 'defaults': pol['defaults']}, d)
            cells[d['name']] = bool(v)
        rows.append({'key': f"vrf:{t['name']}", 'label': t['name'], 'kind': 'vrf', 'tenant': t['name'], 'cells': cells})
        for n in t.get('networks') or []:
            cells = {}
            for d in devs:
                _, nets = P.placement({'tenants': [t], 'defaults': pol['defaults']}, d)
                x = next((x for x in nets if x['name'] == n['name']), None)
                cells[d['name']] = 'gw' if x and x.get('gw') and d['role'] in ('leaf', 'vtep') else bool(x)   # 실제 배치 기준 — 게이트웨이 SVI 는 리프만 (F&L 리프·BGW = L2 만. A-BVTEP 는 12/01 철거, vtep 역할은 옛 정책 호환용)
            rows.append({'key': f"net:{n['name']}", 'label': n['name'], 'kind': 'net', 'tenant': t['name'], 'cells': cells})
    return {'devices': [{'name': d['name'], 'site': d['site'], 'role': d['role'], 'platform': d['platform'],
                         'active': d['site'] in sites} for d in devs], 'rows': rows}


# =====================================================================
# 점검 (드리프트)
# =====================================================================
def item_pats(key, exp, got, pol):
    """드리프트 항목(vrf:이름 / net:이름)과 관련된 설정 줄을 고르는 정규식 — 이름·VNI·VLAN 번호 (12/01)"""
    kind, name = key.split(':', 1)
    if kind == 'vrf':
        e = exp['vrfs'].get(name) or got['vrfs'].get(name) or {}
        pats = [rf'(^|\s){re.escape(name)}(\s|$)']
        if e.get('l3vni'):
            pats.append(rf'\b{e["l3vni"]}\b')
        t = next((t for t in pol.get('tenants') or [] if t['name'] == name), None)
        if t and t.get('l3vni_vlan'):
            pats.append(rf'[Vv]lan ?{t["l3vni_vlan"]}\b')
        return pats
    vid = next((v for v, e in exp['nets'].items() if e['name'] == name), None)
    if vid is None:
        vid = next((v for v, g in got['nets'].items() if str(g.get('name') or v) == name), None)
    if vid is None:
        return []
    vni = (exp['nets'].get(vid) or got['nets'].get(vid) or {}).get('vni')
    pats = [rf'(^|\s)[Vv]lan ?{vid}\b', rf'vlan [\d,\-]*\b{vid}\b']
    if vni:
        pats.append(rf'\b{vni}\b')
    return pats


def mgmt_text(pol, inv, d):
    """정책 mgmt: 절로 만든 이 장비의 관리 기본 설정 (Day-1 과 같은 템플릿, 주석 뺌) — 점검용 (12/02)"""
    if not pol.get('mgmt'):
        return ''
    global _env
    _env = _env or R.env()
    pw, comm = R.secrets()
    t = _env.get_template(f"mgmt_{d['platform']}.j2").render(device=d, m=P.mgmt_context(inv, d, pw, comm, pol))
    return '\n'.join(l for l in t.splitlines() if l.strip() and not l.lstrip().startswith('!')) + '\n'


def base_cells(pol, inv, d, running):
    """기준선 항목 → 드리프트 칸. 다른 곳은 정책 줄('+' = 장비에 없음) / 장비 줄을 나란히 (12/02)"""
    out = []
    for it in BL.check(pol, inv, d, running, mgmt_text(pol, inv, d)):
        c = {'state': it['state'], 'detail': it['detail'], 'note': None}
        if it['state'] != 'ok':                            # 고치는 방법 안내 (참고 표시는 안 씀)
            c['detail'] = it['detail'] + ['감시 전용 — 담당자가 고침' if it['mode'] == 'watch' else 'Day-1(관리 기본 설정)을 다시 돌리면 복구']
        if it['state'] != 'ok':
            pats = [r'^' + re.escape(l.strip()) + r'$' for m, l in it.get('miss') or []]
            pats += [re.escape(x.split()[-1]) + r'\b' for x in it['detail'] if x.startswith('정책에 없는')]
            want = BL.want(pol, inv, d, mgmt_text(pol, inv, d))[it['key'][5:]]
            if pats:
                w, r = D.side_by_side(want, running, pats)
                c.update(want=w[:80], have=r[:80])
        out.append((it, c))
    return out


def drift_compute(send=True):
    pol, inv = load_policy(), load_inv()
    sites = evpn_sites(inv)
    devs, rows, total = {}, [], 0
    order = []
    for t in pol.get('tenants') or []:
        order.append((f"vrf:{t['name']}", t['name'], 'vrf', t['name']))
        for n in t.get('networks') or []:
            order.append((f"net:{n['name']}", f"{n['name']} (VLAN {n['vlan']})", 'net', t['name']))
    extra = {}
    for d in inv['devices']:
        if d['site'] not in sites:
            continue
        bk = latest_backup(d)
        if not bk:
            devs[d['name']] = {'site': d['site'], 'role': d['role'], 'platform': d['platform'], 'backup': None,
                               'cells': {}, 'drift': None}
            continue
        got = D.facts(d['platform'], bk['text'])
        exp = D.expected(pol, d, inv)
        items = D.compare(exp, got)
        want = None                                     # 정책으로 만든 이 장비 설정 (다른 항목이 있을 때만 만듦)
        notes = dict(D.gw_notes(pol, d, got))
        cells = {}
        for it in items:
            if it['key'] in notes:
                it['note'] = notes[it['key']]
            cells[it['key']] = {'state': it['state'], 'detail': it.get('detail') or [], 'note': it.get('note')}
            if it['state'] != 'ok':                     # 어느 줄이 다른지: 정책 줄('+' = 장비에 없음) / 장비 줄('-' = 정책에 없음) (12/01)
                if want is None:
                    want = render_dev(pol, inv, d) or ''
                pats = item_pats(it['key'], exp, got, pol)
                if pats:
                    w, r = D.side_by_side(want, bk['text'], pats)
                    cells[it['key']].update(want=w[:80], have=r[:80])
            if it['state'] == 'extra' and it['key'] not in dict((o[0], 1) for o in order):
                extra[it['key']] = (it['key'], it['label'], it['kind'], it.get('tenant'))
        for it, c in base_cells(pol, inv, d, bk['text']):         # 정책 기준선 (12/02)
            items.append(it)
            cells[it['key']] = c
        n = sum(1 for it in items if it['state'] in ('missing', 'diff', 'extra'))
        total += n
        devs[d['name']] = {'site': d['site'], 'role': d['role'], 'platform': d['platform'],
                           'backup': {'rev': bk['rev'], 'date': bk['date']}, 'cells': cells, 'drift': n}
    for area, label in BL.AREAS:
        if pol.get(area):
            mode = pol[area].get('mode', 'watch')
            order.append((f'base:{area}', f"{label} · {'관리' if mode == 'manage' else '감시'}", 'base', None))
    for key, label, kind, tenant in order + sorted(extra.values()):
        rows.append({'key': key, 'label': label, 'kind': kind, 'tenant': tenant, 'extra': key in extra})
    res = {'time': now(), 'commit': head(), 'total': total, 'rows': rows, 'devices': devs,
           'sites': sites, 'skipped_sites': [s for s in inv['sites'] if s not in sites]}
    if send:
        res['zabbix'] = zbx_send(total)
    write_atomic(os.path.join(DATA, 'drift.json'), json.dumps(res, ensure_ascii=False, indent=1))
    return res


def drift_last():
    try:
        with open(os.path.join(DATA, 'drift.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def zbx_send(value, key=None, more=None):
    """Zabbix trapper 로 값 전송 (기본 = 드리프트 건수, sender 프로토콜, 중앙 서버 자기 자신). more = 같이 보낼 {키: 값}"""
    rows = [{'host': ZBX_HOST, 'key': key or ZBX_KEY, 'value': str(value)}]
    rows += [{'host': ZBX_HOST, 'key': k, 'value': str(v)} for k, v in (more or {}).items()]
    data = json.dumps({'request': 'sender data', 'data': rows}).encode()
    try:
        with socket.create_connection(ZBX, timeout=3) as s:
            s.sendall(b'ZBXD\x01' + struct.pack('<Q', len(data)) + data)
            resp = s.recv(4096)
        info = json.loads(resp[13:].decode(errors='replace')).get('info', '')
        return ('전송됨' if f'processed: {len(rows)}' in info else '거부됨') + f' ({info})'
    except Exception as e:
        return f'전송 실패: {e}'


# =====================================================================
# 가져오기 (장비 → 정책)
# =====================================================================
def import_plan():
    pol, inv = load_policy(), load_inv()
    facts = {}
    for d in inv['devices']:
        if d['site'] not in evpn_sites(inv):
            continue
        bk = latest_backup(d)
        if bk:
            facts[d['name']] = D.facts(d['platform'], bk['text'])
    p = D.propose(pol, inv, facts)
    items = []
    for g in p['gw']:
        sid = f"@{g['site']}" if g.get('site') else ''
        items.append({'id': f"gw:{g['network']}{sid}", 'kind': 'gw', 'title': f"{g['network']}{' Site ' + g['site'] if sid else ''} 게이트웨이 {g['gw']}",
                      'detail': f"정책 {g['old'] or '비어 있음'} → {g['gw']} (근거 {', '.join(g['from'])})", 'data': g})
    for x in p['nets']:
        n = x['net']
        items.append({'id': f"net:{n['name']}", 'kind': 'net', 'title': f"{x['tenant']} 에 네트워크 {n['name']} 추가",
                      'detail': f"VLAN {n['vlan']} / VNI {n['vni']} / gw {n['gw'] or '-'} / 사이트 {','.join(n['sites'])}", 'data': x})
    for t in p['tenants']:
        items.append({'id': f"tenant:{t['name']}", 'kind': 'tenant', 'title': f"테넌트 {t['name']} 추가 (정책에 없음)",
                      'detail': f"L3 VNI {t['l3vni']}, 네트워크 {len(t['networks'])}개, 장비 {', '.join(t['_seen'])}", 'data': t})
    return {'items': items, 'conflicts': p['conflicts'], 'devices': sorted(facts)}


def import_text(ids):
    plan = {i['id']: i for i in import_plan()['items']}
    text = policy_text()
    done = []
    for i in ids:
        it = plan.get(i)
        if not it:
            continue
        if it['kind'] == 'gw':
            text = E.set_gw(text, it['data']['network'], it['data']['gw'], it['data'].get('site'))
        elif it['kind'] == 'net':
            text = E.add_network(text, it['data']['tenant'], it['data']['net'])
        else:
            t = {k: v for k, v in it['data'].items() if not k.startswith('_')}
            text = E.add_tenant(text, t, f'장비에서 가져옴 {now("%m/%d")}')
        done.append(it['title'])
    return text, done


# =====================================================================
# 작업 (사이트 컨트롤러에 지시)
# =====================================================================
def site_poll():
    while True:
        for s in list(C.SITES):
            try:
                code, d = C.call(s, 'GET', '/status', timeout=5)
            except Exception as e:                      # 토큰·인증서 파일 없음 등
                code, d = 0, str(e)
            site_cache[s] = ({'ok': True, 'commit': d['commit'], 'devices': d['devices'],
                              'running': (d.get('running') or {}).get('id'), 'last': d.get('last') and {
                                  k: d['last'].get(k) for k in ('id', 'playbook', 'state', 'finished', 'check')}}
                             if code == 200 else {'ok': False, 'error': d if isinstance(d, str) else d.get('error')})
            site_cache[s]['checked'] = now('%H:%M:%S')
        time.sleep(10)


# 주기 점검 (12/01): 정해진 간격마다 전 사이트 설정 읽기(04_backup) 작업을 시작 → 끝나면 run_job 이
# 드리프트를 다시 계산해 Zabbix 로 보냄 (1건 이상이면 메일). 다른 작업이 돌고 있으면 5분 뒤 다시 시도. 0 = 끔
DRIFT_EVERY = int(os.environ.get('MFO_DRIFT_EVERY', '3600'))
AUTO_USER = '자동 점검'


RETRY_AFTER = int(os.environ.get('MFO_BACKUP_RETRY', '600'))   # 자동 점검에서 못 읽은 장비만 10분 뒤 한 번 더 (12/02)
retry = {'at': 0, 'devices': None}


def backup_failed(job):
    """자동 점검(설정 읽기)에서 못 읽은 장비를 모아 Zabbix 로 보내고, 정시 점검이면 10분 뒤 그 장비만 재시도 예약 (12/02).
    Zabbix 트리거는 2번 연속(정시 + 재시도) 0 보다 크면 경고 → 잠깐 응답 없던 장비는 재시도로 풀림"""
    inv = load_inv()
    by_site = {}
    for st in job['steps']:
        for s, v in st['site'].items():
            res = v.get('result') or {}
            if res:
                bad = [d for d, r in res.items() if isinstance(r, dict) and (r.get('failed') or r.get('unreachable'))]
            elif v.get('state') != 'done':                  # 사이트 컨트롤러 자체가 실패 → 그 사이트 대상 전부
                want = (st.get('devices') or {}).get(s) if isinstance(st.get('devices'), dict) else None
                bad = want or [d['name'] for d in inv['devices'] if d['site'] == s]
            else:
                bad = []
            if bad:
                by_site.setdefault(s, []).extend(sorted(bad))
    names = [d for v in by_site.values() for d in v]
    job['backup_failed'] = names
    job['backup_failed_sent'] = zbx_send(len(names), ZBX_KEY_BKFAIL, {ZBX_KEY_BKLIST: ', '.join(names) or '-'})
    if names and job['operator'] == AUTO_USER:            # 정시 점검만 재시도 (재시도의 재시도는 없음)
        retry.update(at=time.time() + RETRY_AFTER, devices=by_site)


def drift_poll():
    nxt = time.time() + 300                             # 콘솔 시작 5분 뒤 첫 점검
    while DRIFT_EVERY > 0:
        time.sleep(30)
        if retry['devices'] and time.time() >= retry['at']:
            try:
                start_job({'action': 'read', 'devices': retry['devices']}, AUTO_USER + ' (재시도)')
                retry['devices'] = None
            except ValueError:                          # 다른 작업 실행 중 → 1분 뒤
                retry['at'] = time.time() + 60
            continue
        if time.time() < nxt:
            continue
        try:
            start_job({'action': 'read'}, AUTO_USER)
            nxt = time.time() + DRIFT_EVERY
        except ValueError:                              # 다른 작업 실행 중
            nxt = time.time() + 300


def tsv_row(job, step, s, r):
    try:
        os.makedirs(os.path.dirname(C.LOG), exist_ok=True)
        with open(C.LOG, 'a', encoding='utf-8') as f:
            f.write('\t'.join([now(), job['operator'], step['playbook'], '미리보기' if step['check'] else '적용', s,
                               r.get('id') or '-', r.get('state', '?'), step['commit'],
                               ','.join(r.get('changed') or []) or '-', str(r.get('backup') or '-'), job.get('reason') or '-']) + '\n')
    except OSError:
        pass


def save_job(job):
    write_atomic(os.path.join(DATA, 'jobs', f"{job['id']}.json"), json.dumps(job, ensure_ascii=False, indent=1))


def health_devices(job):
    """배포 전 · 후 확인 대상 — 작업 사이트의 장비 전부 (바뀌지 않은 장비도 영향을 받을 수 있어서)"""
    sites = {s for st in job['steps'] for s in st['sites']}
    return [d for d in load_inv()['devices'] if d['site'] in sites]


def run_job(job):
    hdevs = None
    if not job['check'] and job['action'] != 'read':      # 장비를 바꾸는 작업만 (12/02)
        try:
            hdevs = health_devices(job)
            job['health'] = {'state': 'pre', 'pre': HC.snapshot(hdevs, 'mfo', DEV_PW)}
        except Exception as e:
            job['health'] = {'state': 'error', 'error': f'배포 전 확인 실패: {e}'}
            hdevs = None
    try:
        for i, step in enumerate(job['steps']):
            if job['state'] != 'running':
                step['state'] = 'skipped'
                continue
            step['state'], step['started'] = 'running', now('%H:%M:%S')
            body = {'playbook': step['playbook'], 'check': step['check'], 'commit': step['commit'], 'operator': job['operator']}
            if step.get('devices'):
                body['devices'] = step['devices']
            if step.get('old_commit'):
                body['old_commit'] = step['old_commit']
            for s in step['sites']:
                if isinstance(step.get('devices'), dict):   # 재시도: 사이트마다 자기 장비만 (사이트는 남의 장비를 거부)
                    body['devices'] = step['devices'][s]
                code, d = C.call(s, 'POST', '/jobs', body)
                if code == 202:
                    step['site'][s] = {'id': d['id'], 'state': 'running'}
                else:
                    step['site'][s] = {'state': 'failed', 'error': f"{code or '연결 안 됨'}: {d if isinstance(d, str) else d.get('error')}"}
            t0 = time.time()
            while any(v['state'] == 'running' for v in step['site'].values()) and time.time() - t0 < 1800:
                time.sleep(3)
                for s, v in step['site'].items():
                    if v['state'] != 'running':
                        continue
                    code, d = C.call(s, 'GET', f"/jobs/{v['id']}")
                    if code == 200:
                        v['tail'] = (d.get('log_tail') or '')[-1500:]
                        if d['state'] != 'running':
                            v.update({k: d.get(k) for k in ('state', 'result', 'changed', 'commands', 'backup', 'error', 'commit', 'source')})
                    step['elapsed'] = int(time.time() - t0)
            for s, v in step['site'].items():
                if v['state'] == 'running':
                    v['state'] = 'timeout'
                tsv_row(job, step, s, v)
            ok = all(v['state'] == 'done' for v in step['site'].values())
            step['state'] = 'done' if ok else 'failed'
            if not ok:
                job['state'] = 'failed'
    except Exception as e:
        job['state'], job['error'] = 'failed', str(e)
    if hdevs:                                          # 배포 뒤 확인이 끝나야 작업이 '끝' (화면이 결과까지 받게)
        try:
            job['health']['state'] = 'post'
            post, dr = HC.check(hdevs, job['health']['pre'], 'mfo', DEV_PW)
            job['health'].update(post=post, state='drop' if dr else 'ok', summary=HC.summary(dr),
                                 drops=[{'device': n, 'what': HC.KO[w], 'before': a, 'after': b} for n, w, a, b in dr])
            job['health']['zabbix'] = zbx_send(len(dr), ZBX_KEY_POST, {ZBX_KEY_POSTLIST: HC.summary(dr) or '-'})
        except Exception as e:
            job['health'].update(state='error', error=f'배포 뒤 확인 실패: {e}')
    if job['state'] == 'running':
        job['state'] = 'done'
    job['finished'] = now()
    try:
        job['drift'] = drift_compute()['total']        # 작업마다 사이트가 백업을 올리므로 점검을 새로
    except Exception as e:
        job['drift_error'] = str(e)
    if job['action'] == 'read' and job['operator'].startswith(AUTO_USER):
        try:
            backup_failed(job)
        except Exception as e:
            job['backup_failed_error'] = str(e)
    save_job(job)
    with job_lock:
        active['job'] = None


ACTIONS = {
    'deploy': ('테넌트 배포', ['02_tenants_deploy']),
    'reclaim': ('테넌트 회수', ['03_tenants_reclaim']),
    'restore': ('정책 원복', ['03_tenants_reclaim', '02_tenants_deploy']),
    'read': ('장비 설정 읽기', ['04_backup']),
}


def start_job(req, user):
    act = req.get('action')
    if act not in ACTIONS:
        raise ValueError('없는 작업')
    inv = load_inv()
    title, pbs = ACTIONS[act]
    check = bool(req.get('check', True)) if act != 'read' else False
    commit = head()
    old = req.get('old_commit')
    if 'reclaim' in act or act == 'restore':
        if not old or not re.fullmatch(r'[0-9a-f]{4,40}', old):
            raise ValueError('회수·원복은 이전 정책 버전(old_commit)이 필요')
    allowed = evpn_sites(inv) if act != 'read' else list(C.SITES)
    sites = [s for s in (req.get('sites') or allowed) if s in allowed]
    if not sites:
        raise ValueError('대상 사이트 없음 (F&L 사이트는 테넌트 작업 제외)')
    devs = req.get('devices')                                # 자동 재시도: {사이트: [장비]} (12/02)
    if isinstance(devs, dict):
        devs = {k: [x for x in v if isinstance(x, str)] for k, v in devs.items() if k in sites and v}
        sites = [s for s in sites if s in devs]
        if not sites:
            raise ValueError('대상 장비 없음')
    else:
        devs = None
    reason = need_reason(req) if not check and act != 'read' else (str(req.get('reason') or '').strip()[:100] or None)
    with job_lock:
        if active['job']:
            raise ValueError(f"다른 작업 실행 중: {active['job']['title']}")
        job = {'id': now('%Y%m%d-%H%M%S') + '-C', 'action': act, 'title': title + (' 미리보기' if check else ''),
               'operator': user, 'state': 'running', 'started': now(), 'check': check, 'reason': reason,
               'steps': [{'playbook': pb, 'check': check, 'commit': commit, 'old_commit': old if pb.startswith('03') else None,
                          'sites': sites, 'site': {}, 'state': 'wait', 'devices': devs} for pb in pbs]}
        active['job'] = job
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return job


def get_job(jid):
    j = active['job']
    if j and j['id'] == jid:
        return j
    p = os.path.join(DATA, 'jobs', f'{jid}.json')
    if re.fullmatch(r'[\w-]+', jid) and os.path.exists(p):
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    return None


def history(n=150):
    rows = []
    try:
        with open(C.LOG, encoding='utf-8') as f:
            lines = f.readlines()[-n:]
    except OSError:
        lines = []
    for l in reversed(lines):
        c = l.rstrip('\n').split('\t')
        if len(c) >= 10:
            rows.append(dict(zip(('time', 'operator', 'playbook', 'mode', 'site', 'id', 'state', 'commit', 'changed', 'backup', 'reason'), c)))
    return rows


def console_jobs(n=20):
    d = os.path.join(DATA, 'jobs')
    files = sorted(os.listdir(d), reverse=True)[:n] if os.path.isdir(d) else []
    out = []
    for f in files:
        try:
            with open(os.path.join(d, f), encoding='utf-8') as fh:
                j = json.load(fh)
            out.append({k: j.get(k) for k in ('id', 'title', 'operator', 'state', 'started', 'finished', 'drift', 'reason')})
        except (OSError, ValueError):
            pass
    return out


# =====================================================================
# 장비 증설 (ZTP) — 사이트 서버 ztp.py 와 짝 (12/01)
# =====================================================================
ztp_lock = threading.Lock()
ztp_cache = {}                    # 사이트 → 사이트 서버 /ztp 응답 (10초마다)


def ztp_follow_load():
    try:
        with open(os.path.join(DATA, 'ztp.json'), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def ztp_follow_save(fl):
    write_atomic(os.path.join(DATA, 'ztp.json'), json.dumps(fl, ensure_ascii=False, indent=1))


def ztp_sites():
    return sorted({d['site'] for d in load_inv(True)['devices'] if d.get('ztp') == 'pending'})


def ztp_render(name, operator):
    inv = load_inv(True)
    d = next((x for x in inv['devices'] if x['name'] == name and x.get('ztp') == 'pending'), None)
    if not d:
        raise ValueError(f'ZTP 후보가 아님: {name}')
    if d['platform'] != 'eos':
        raise ValueError('ZTP 는 Arista(eos) 만 준비됨')
    import ipaddress
    import jinja2
    zone = ipaddress.ip_network(inv['sites'][d['site']]['mgmt_zone'])
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(os.path.join(WORK, 'templates')), keep_trailing_newline=True,
                             trim_blocks=True, lstrip_blocks=True)
    operator = re.sub(r'[^\w.-]', '', operator.encode('ascii', 'ignore').decode()) or 'console'   # 장비 설정에 한글 안 넣음
    u = BL.ztp_underlay_vars(load_policy(), inv, d)     # 12/03: 언더레이도 정책(underlay 절)이 원본 — 손으로 쓴 장비별 파일 안 씀
    underlay = env.get_template('ztp_underlay_eos.j2').render(d=d, u=u).rstrip() if u else ''
    return d, env.get_template('ztp_eos.j2').render(d=d, gw=str(zone.network_address + 1), pw=DEV_PW, operator=operator,
                                                    site_server=str(zone.network_address + 10),          # Day-1 SSH ACL 과 같은 값 (12/01)
                                                    central=inv.get('mgmt', {}).get('central_server', '10.255.0.10'),
                                                    stamp=now('%m/%d %H:%M'), underlay=underlay)


def zbx(method, params, tok=None):
    import urllib.request
    h = {'Content-Type': 'application/json-rpc'}
    if tok:
        h['Authorization'] = f'Bearer {tok}'
    req = urllib.request.Request(ZBX_API, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(), h)
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.load(r)
    if 'error' in d:
        raise RuntimeError(f"Zabbix {method}: {d['error'].get('data') or d['error'].get('message')}")
    return d['result']


def zabbix_add(dev, inv):
    """같은 사이트·역할·플랫폼의 기존 장비 호스트를 복제해 등록 (템플릿·그룹·매크로·태그·proxy 같음, IP 만 다름)"""
    like = next((x['name'] for x in inv['devices'] if x['site'] == dev['site'] and x['role'] == dev['role']
                 and x['platform'] == dev['platform'] and not x.get('ztp')), None)
    if not like:
        raise RuntimeError('복제할 기존 장비가 Zabbix 기준 목록에 없음')
    tok = zbx('user.login', {'username': ZBX_USER, 'password': ZBX_PASS})
    try:
        if zbx('host.get', {'filter': {'host': [dev['name']]}, 'output': ['hostid']}, tok):
            return f"이미 등록됨 ({dev['name']})"
        src = zbx('host.get', {'filter': {'host': [like]}, 'output': ['monitored_by', 'proxyid', 'proxy_groupid', 'status'],
                               'selectInterfaces': 'extend', 'selectHostGroups': ['groupid'], 'selectParentTemplates': ['templateid'],
                               'selectMacros': ['macro', 'value', 'type', 'description'], 'selectTags': ['tag', 'value']}, tok)
        if not src:
            raise RuntimeError(f'Zabbix 에 {like} 없음')
        h = src[0]
        ifs = [{k: i[k] for k in ('type', 'main', 'useip', 'port', 'details') if k in i} | {'ip': dev['mgmt_ip'], 'dns': ''}
               for i in h['interfaces']]
        p = {'host': dev['name'], 'name': dev['name'], 'groups': h['hostgroups'], 'templates': h['parentTemplates'],
             'macros': h['macros'], 'tags': h['tags'], 'interfaces': ifs, 'monitored_by': h['monitored_by']}
        if h['monitored_by'] == '1':
            p['proxyid'] = h['proxyid']
        elif h['monitored_by'] == '2':
            p['proxy_groupid'] = h['proxy_groupid']
        hid = zbx('host.create', p, tok)['hostids'][0]
        return f"Zabbix 등록 {dev['name']} (hostid {hid}, {like} 설정 복제)"
    finally:
        try:
            zbx('user.logout', [], tok)
        except Exception:
            pass


def ztp_start_day1(site, name):
    """합류 장비 하나에 관리 기본 설정 적용 — 콘솔 작업으로 (진행 창에 보임). 다른 작업 중이면 None"""
    with job_lock:
        if active['job']:
            return None
        job = {'id': now('%Y%m%d-%H%M%S') + '-C', 'action': 'ztp', 'title': f'ZTP 합류 {name}: 관리 기본 설정 (Day-1)',
               'operator': 'ZTP', 'state': 'running', 'started': now(), 'check': False,
               'steps': [{'playbook': '01_mgmt_baseline', 'check': False, 'commit': head(), 'devices': [name],
                          'sites': [site], 'site': {}, 'state': 'wait'}]}
        active['job'] = job
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return job['id']


def ztp_step(site, e, fl):
    """관리 연결(online) 된 장비 하나의 후속 작업을 한 칸 진행"""
    key = f"{site}|{e['mac']}"
    r = fl.setdefault(key, {'name': e['name'], 'step': 'day1', 'log': []})
    if r['name'] != e['name']:
        r.update(name=e['name'], step='day1', job=None, error=None)
    def note(t):
        r['log'] = (r.get('log') or [])[-20:] + [f"{now('%H:%M:%S')} {t}"]
        C.call(site, 'POST', '/ztp/mark', {'mac': e['mac'], 'note': t})
    if r['step'] == 'day1':
        if not r.get('job'):
            jid = ztp_start_day1(site, e['name'])
            if jid:
                r['job'] = jid
                note(f'Day-1 시작 (작업 {jid})')
            return
        j = get_job(r['job'])
        if not j or j['state'] == 'running':
            return
        if j['state'] != 'done':
            r.update(step='failed', error='Day-1 실패 — 작업 기록에서 로그 확인 후 "다시 시도"')
            note(r['error'])
            return
        r['step'] = 'zabbix'
        note('Day-1 끝')
    if r['step'] == 'zabbix':
        dev = next((d for d in load_inv(True)['devices'] if d['name'] == e['name']), None)
        try:
            note(zabbix_add(dev, load_inv(True)))
        except Exception as ex:
            r.update(step='failed', error=f'Zabbix 등록 실패: {ex}')
            note(r['error'])
            return
        code, d = C.call(site, 'POST', '/ztp/mark', {'mac': e['mac'], 'state': 'joined', 'note': '합류 — Day-1·Zabbix 등록 끝'})
        if code != 200:
            r.update(step='failed', error=f"합류 표시 실패: {d if isinstance(d, str) else d.get('error')}")
            return
        r['step'] = 'done'
        r['log'].append(f"{now('%H:%M:%S')} 합류")


def ztp_poll():
    while True:
        time.sleep(10)
        try:
            sites = ztp_sites()
        except Exception:
            continue
        for s in sites:
            try:
                code, d = C.call(s, 'GET', '/ztp', timeout=5)
            except Exception as ex:
                code, d = 0, str(ex)
            ztp_cache[s] = d if code == 200 else {'error': d if isinstance(d, str) else d.get('error'), 'code': code}
            if code != 200:
                continue
            with ztp_lock:
                fl = ztp_follow_load()
                before = json.dumps(fl, sort_keys=True)
                for e in d['devices']:
                    key = f"{s}|{e['mac']}"
                    if e.get('state') == 'online' and e.get('name') and (fl.get(key) or {}).get('step') not in ('failed', 'done'):
                        try:
                            ztp_step(s, e, fl)
                        except Exception as ex:
                            fl.setdefault(key, {'name': e['name'], 'log': []}).update(step='failed', error=str(ex))
                    elif e.get('state') in ('waiting', 'approved') and key in fl:
                        fl.pop(key)                        # 장비 초기화 뒤 다시 ZTP — 후속 기록도 새로
                if json.dumps(fl, sort_keys=True) != before:
                    ztp_follow_save(fl)


def api_ztp(user, q):
    sites = ztp_sites()
    fl = ztp_follow_load()
    out = {}
    for s in sites:
        d = ztp_cache.get(s)
        if d is None:
            code, d = C.call(s, 'GET', '/ztp', timeout=5)
            d = d if code == 200 else {'error': d if isinstance(d, str) else d.get('error')}
        d = dict(d)
        if 'devices' in d:
            d['devices'] = [dict(e, follow=fl.get(f"{s}|{e['mac']}")) for e in d['devices']]
        out[s] = d
    return {'sites': out, 'server': {s: C.SITES.get(s) for s in sites}}


def api_ztp_config(user, q):
    name = (q.get('name') or [''])[0]
    d, text = ztp_render(name, user)
    return {'name': name, 'mgmt_ip': d['mgmt_ip'], 'config': text,
            'underlay': '---- underlay' in text}       # 12/03: 정책 underlay 절에 그 장비가 있으면 생성됨


def post_ztp_approve(user, b):
    site, mac, name = str(b.get('site', '')), str(b.get('mac', '')), str(b.get('name', ''))
    if site not in C.SITES:
        raise ValueError('사이트 틀림')
    d, text = ztp_render(name, user)
    if d['site'] != site:
        raise ValueError(f'{name} 은 사이트 {d["site"]} 장비')
    code, r = C.call(site, 'POST', '/ztp/approve', {'mac': mac, 'name': name, 'config': text, 'operator': user})
    if code != 200:
        raise ValueError(r if isinstance(r, str) else r.get('error'))
    ztp_cache.pop(site, None)
    return r


def post_ztp_forget(user, b):
    site = str(b.get('site', ''))
    code, r = C.call(site, 'POST', '/ztp/forget', {'mac': b.get('mac')})
    if code != 200:
        raise ValueError(r if isinstance(r, str) else r.get('error'))
    with ztp_lock:
        fl = ztp_follow_load()
        fl.pop(f"{site}|{r['mac']}", None)
        ztp_follow_save(fl)
    ztp_cache.pop(site, None)
    return r


def post_ztp_retry(user, b):
    key = f"{b.get('site')}|{b.get('mac')}"
    with ztp_lock:
        fl = ztp_follow_load()
        r = fl.get(key)
        if not r or r.get('step') != 'failed':
            raise ValueError('다시 시도할 후속 작업 없음')
        r.update(step='zabbix' if 'Zabbix' in (r.get('error') or '') or '합류 표시' in (r.get('error') or '') else 'day1',
                 job=None, error=None)
        r['log'].append(f"{now('%H:%M:%S')} 다시 시도 ({user})")
        ztp_follow_save(fl)
    return {'ok': True}


# =====================================================================
# API
# =====================================================================
def api_overview(user, q):
    inv, pol = load_inv(), load_policy()
    h = policy_history(1)
    dr = drift_last()
    return {'user': user, 'policy': h[0] if h else {'commit': head()}, 'sites': site_cache,
            'site_info': {s: dict(v, ip=C.SITES.get(s)) for s, v in inv['sites'].items()},
            'devices': inv['devices'], 'tenants': len(pol.get('tenants') or []),
            'networks': sum(len(t.get('networks') or []) for t in pol.get('tenants') or []),
            'drift': dr and {'time': dr['time'], 'total': dr['total'], 'commit': dr['commit'],
                             'devices': {k: v['drift'] for k, v in dr['devices'].items()}, 'zabbix': dr.get('zabbix')},
            'active': active['job'], 'recent': history(8), 'zabbix_url': ZABBIX_URL, 'central': '10.255.0.10'}


def api_policy(user, q):
    text = policy_text()
    pol, errs, warns = check_text(text)
    inv = load_inv()
    nums = {s: E.next_numbers(pol, s) for s in E.SCOPE} if pol else {}
    return {'text': text, 'commit': head(), 'policy': pol, 'errors': errs, 'warnings': warns,
            'placement': placement_table(pol, inv) if pol and not errs else None, 'next': nums,
            'history': policy_history()}


def api_backups(user, q):
    inv = load_inv()
    dev = (q.get('device') or [''])[0]
    if not dev:
        out = []
        for d in inv['devices']:
            bk = git(BACKUPS, 'log', '-1', '--format=%ad', '--date=format:%m/%d %H:%M', f"site-{d['site']}", '--', f"{d['name']}.cfg", check=False).strip()
            cnt = git(BACKUPS, 'rev-list', '--count', f"site-{d['site']}", '--', f"{d['name']}.cfg", check=False).strip()
            out.append({'name': d['name'], 'site': d['site'], 'role': d['role'], 'platform': d['platform'],
                        'last': bk or None, 'count': int(cnt or 0)})
        return {'devices': out}
    d = next((x for x in inv['devices'] if x['name'] == dev), None)
    if not d:
        raise ValueError('없는 장비')
    br = f"site-{d['site']}"
    out = git(BACKUPS, 'log', '-n40', '--format=%h\x1f%ad\x1f%s', '--date=format:%m/%d %H:%M', br, '--', f'{dev}.cfg', check=False)
    rows = []
    for l in out.splitlines():
        h, dt, s = l.split('\x1f')
        rows.append({'rev': h, 'date': dt, 'subject': s})
    a, b = (q.get('a') or [''])[0], (q.get('b') or [''])[0]
    res = {'device': dev, 'history': rows}
    if a and re.fullmatch(r'[0-9a-f]{4,40}', a):
        if b and re.fullmatch(r'[0-9a-f]{4,40}', b):
            res['diff'] = git(BACKUPS, 'diff', a, b, '--', f'{dev}.cfg', check=False)
        else:
            res['text'] = git(BACKUPS, 'show', f'{a}:{dev}.cfg', check=False)
    return res


def api_policy_diff(user, q):
    a, b = (q.get('a') or [''])[0], (q.get('b') or ['HEAD'])[0]
    for x in (a, b):
        if not re.fullmatch(r'[0-9a-f]{4,40}|HEAD', x):
            raise ValueError('버전 형식 틀림')
    return {'diff': git(WORK, 'diff', a, b, '--', POLICY)}


def api_sitelog(user, q):
    s, jid = (q.get('site') or [''])[0].upper(), (q.get('id') or [''])[0]
    if s not in C.SITES or not re.fullmatch(r'[\w-]+', jid):
        raise ValueError('사이트·작업 ID 틀림')
    code, d = C.call(s, 'GET', f'/jobs/{jid}/log', timeout=10)
    return {'log': d if code == 200 else f'못 가져옴 ({code or "연결 안 됨"}): {d}'}


def post_validate(user, b):
    pol, errs, warns = check_text(b.get('text', ''))
    return {'errors': errs, 'warnings': warns, 'diff': udiff(policy_text(), b.get('text', ''), '현재 정책', '편집 중')}


def post_save(user, b):
    msg = (b.get('message') or '정책 편집').strip()[:80]
    return commit_policy(b.get('text', ''), msg, user, need_reason(b))


def post_tenant_plan(user, b):
    pol, inv = load_policy(), load_inv()
    t = E.tenant_from_form(pol, b)
    pre = []
    try:
        text = E.add_tenant(policy_text(), t, f'콘솔 추가 ({user} {now("%m/%d")})') if t['name'] else policy_text()
    except ValueError as e:                              # 이미 있는 이름
        text, pre = policy_text(), [str(e)]
    new, errs, warns = check_text(text)
    errs = pre + errs
    if not t['name']:
        errs = ['테넌트 이름을 넣으세요'] + errs
    devs = []
    if new and not errs:
        for d in inv['devices']:
            v, n = P.placement({'tenants': [t], 'defaults': new['defaults']}, d)
            if v or n:
                devs.append({'device': d['name'], 'site': d['site'], 'role': d['role'], 'platform': d['platform'],
                             'vrf': bool(v), 'nets': [x['name'] for x in n], 'active': d['site'] in evpn_sites(inv),
                             'config': render_dev({'tenants': [t], 'defaults': new['defaults']}, inv, d, full=new)})
    notes, info = [], []                                 # notes = 주의 (손으로 할 일), info = 정보 (12/01)
    if len({s for n in t['networks'] for s in n['sites']}) > 1 or t.get('l3_multisite'):
        if any(P.l2_stretched(n) for n in t['networks']):   # 12/07 양식 L2 확장 선택
            info.append('A 2세대–B L2 확장: 양 사이트 리프에 같은 게이트웨이(Anycast), 양 BGW 에 VRF · L3 VNI + L2 VNI(사이트 간 BUM 은 ingress-replication). A 1세대는 제외. BGW 간 EVPN 이웃 · DCI 는 기존 것을 그대로 씀 (추가 작업 없음)')
        else:
            info.append('A 2세대–B 연동: A 2세대 리프 · B 리프(VRF · 사이트별 게이트웨이)와 양 BGW(L3 VNI)에 자동으로 들어감. A 1세대는 제외. BGW 간 EVPN 이웃 · DCI 는 기존 것을 그대로 씀 (추가 작업 없음)')
    if t.get('overlay') == 'flood-learn':
        info.append('A 1세대 로컬: 1세대 리프 4대에 L2(VLAN · VNI · 멀티캐스트 그룹)만 들어감. 1세대에는 게이트웨이 장비가 없어 게이트웨이는 넣지 않음. 2세대 · Site B 와 연결 안 됨')
    elif t.get('networks') and all(n['sites'] == ['A'] for n in t['networks']):
        info.append('A 2세대 로컬: 2세대 리프에만 들어감 (VRF + Anycast 게이트웨이). 1세대와 연결 안 됨')
    if t.get('external'):
        notes.append('외부 연결: 보더 리프에는 VRF 만 들어감. 외부 라우터와 잇는 서브인터페이스·라우팅은 수동')
    return {'tenant': t, 'yaml': '\n'.join(E.tenant_block(t)), 'errors': errs,
            'warnings': [w for w in warns if t['name'] and t['name'] in w] + notes, 'info': info, 'devices': devs,
            'rt': {'l3': f"{new['defaults']['rt_asn']}:{t['l3vni']}" if new and t.get('l3vni') else '없음'}}


def post_tenant_add(user, b):
    plan = post_tenant_plan(user, b)
    if plan['errors']:
        raise ValueError(' / '.join(plan['errors'][:5]))
    reason = need_reason(b)
    t = plan['tenant']
    text = E.add_tenant(policy_text(), t, f'콘솔 추가 ({user} {now("%m/%d")})')
    r = commit_policy(text, f"테넌트 {t['name']} 추가 (" + (f"L3 VNI {t['l3vni']}" if t.get('l3vni') else "A 1세대 L2 전용") + ")", user, reason)
    return dict(r, tenant=t['name'])


def post_reclaim_plan(user, b):
    name = b.get('name', '')
    old_text = policy_text()
    new_text = E.remove_tenant(old_text, name)
    new, errs, _ = check_text(new_text)
    inv = load_inv()
    return {'name': name, 'errors': errs, 'diff': udiff(old_text, new_text, '현재 정책', f'{name} 뺀 정책'),
            'devices': preview(new, inv, old=yaml.safe_load(old_text)) if not errs else []}


def post_reclaim(user, b):
    name = b.get('name', '')
    reason = need_reason(b)
    new_text = E.remove_tenant(policy_text(), name)
    return commit_policy(new_text, f'테넌트 {name} 회수', user, reason)


def post_restore(user, b):
    target = b.get('target', '')
    if not re.fullmatch(r'[0-9a-f]{4,40}', target):
        raise ValueError('버전 형식 틀림')
    return commit_policy(policy_text(target), f'정책 원복 → {target}', user, need_reason(b))


def post_restore_plan(user, b):
    target = b.get('target', '')
    if not re.fullmatch(r'[0-9a-f]{4,40}', target):
        raise ValueError('버전 형식 틀림')
    cur, tgt = policy_text(), policy_text(target)
    inv = load_inv()
    old, new = yaml.safe_load(cur), yaml.safe_load(tgt)
    rm = [x for x in preview(new, inv, old=old) if x['lines']]
    return {'diff': udiff(cur, tgt, '현재 정책', f'{target} 정책'), 'reclaim': rm}


def post_import(user, b):
    ids = b.get('ids') or []
    text, done = import_text(ids)
    if b.get('dry'):
        _, errs, warns = check_text(text)
        return {'diff': udiff(policy_text(), text, '현재 정책', '가져오기 반영'), 'errors': errs, 'done': done}
    if not done:
        raise ValueError('고른 항목 없음')
    return dict(commit_policy(text, '장비에서 가져오기: ' + ', '.join(done)[:60], user), done=done)


def post_job(user, b):
    j = start_job(b, user)
    return {'id': j['id']}


GET = {
    '/api/overview': api_overview,
    '/api/console/list': lambda u, q: api_console_list(u, q),
    '/api/policy': api_policy,
    '/api/policy/diff': api_policy_diff,
    '/api/preview': lambda u, q: {'commit': head(), 'devices': preview(load_policy(), load_inv())},
    '/api/drift': lambda u, q: {'drift': drift_last()},
    '/api/import': lambda u, q: import_plan(),
    '/api/backups': api_backups,
    '/api/history': lambda u, q: {'rows': history(), 'console': console_jobs()},
    '/api/job': lambda u, q: {'job': get_job((q.get('id') or [''])[0])},
    '/api/sitelog': api_sitelog,
    '/api/ztp': api_ztp,
    '/api/ztp/config': api_ztp_config,
}
POST = {
    '/api/policy/validate': post_validate,
    '/api/policy/save': post_save,
    '/api/tenant/plan': post_tenant_plan,
    '/api/tenant/add': post_tenant_add,
    '/api/reclaim/plan': post_reclaim_plan,
    '/api/reclaim': post_reclaim,
    '/api/restore/plan': post_restore_plan,
    '/api/restore': post_restore,
    '/api/drift/check': lambda u, b: {'drift': drift_compute()},
    '/api/import': post_import,
    '/api/jobs': post_job,
    '/api/ztp/approve': post_ztp_approve,
    '/api/ztp/forget': post_ztp_forget,
    '/api/ztp/retry': post_ztp_retry,
}


# =====================================================================
# 웹 터미널 (12/04) — 개요 구성 그림에서 장비 박스를 누르면 중앙이 관리망으로 장비에 SSH 접속
#   브라우저 ↔ 웹소켓(표준 라이브러리로 직접 구현) ↔ 중앙의 pty(sshpass ssh admin@관리IP)
#   로그인한 사람만, 인벤토리에 있는 장비만(주소를 직접 못 줌), 같은 출처에서만. 접속·종료는 계정 이름으로 로그에 남김.
# =====================================================================
WS_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
SSH_IDLE_SEC = 1800


def ws_frame(op, data):
    n = len(data)
    head = bytes([0x80 | op]) + (bytes([n]) if n < 126 else b'\x7e' + struct.pack('>H', n) if n < 65536 else b'\x7f' + struct.pack('>Q', n))
    return head + data


def ws_read(rfile):
    """프레임 하나 → (op, 내용). 연결이 끊기면 (8, b'')"""
    h = rfile.read(2)
    if len(h) < 2:
        return 8, b''
    op, n, masked = h[0] & 0x0f, h[1] & 0x7f, h[1] & 0x80
    if n == 126:
        n = struct.unpack('>H', rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack('>Q', rfile.read(8))[0]
    if n > 1_000_000:
        return 8, b''
    mask = rfile.read(4) if masked else b''
    data = rfile.read(n)
    if len(data) < n:
        return 8, b''
    if masked:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return op, data


def ssh_session(h, user, dev, cols, rows):          # dev = {name, mgmt_ip, login, pw}
    """웹소켓으로 올리고(101) pty 의 ssh 와 양방향으로 이어 줌. 끝날 때까지 돌아오지 않음"""
    key = h.headers.get('Sec-WebSocket-Key', '')
    acc = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    h.wfile.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                   f'Sec-WebSocket-Accept: {acc}\r\n\r\n').encode())
    h.wfile.flush()
    h.close_connection = True
    lock = threading.Lock()

    def send(op, data):
        with lock:
            h.wfile.write(ws_frame(op, data))
            h.wfile.flush()

    env = dict(os.environ, SSHPASS=dev['pw'], TERM='xterm-256color', LANG='C.UTF-8')
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe('sshpass', ['sshpass', '-e', 'ssh', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                               '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=30',
                               f'{dev["login"]}@{dev["mgmt_ip"]}'], env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))
    print(f'{now()} SSH 열림 {user} → {dev["name"]} {dev["mgmt_ip"]} {h.client_address[0]}', flush=True)
    stop = threading.Event()

    def pump():                                  # ssh 출력 → 브라우저
        try:
            while not stop.is_set():
                if select.select([fd], [], [], 1)[0]:
                    d = os.read(fd, 4096)
                    if not d:
                        break
                    send(2, d)
        except OSError:
            pass
        stop.set()
        try:
            send(8, b'')
        except OSError:
            pass
    threading.Thread(target=pump, daemon=True).start()
    h.connection.settimeout(SSH_IDLE_SEC)
    try:
        while not stop.is_set():
            op, data = ws_read(h.rfile)          # 브라우저 → ssh (입력·크기 변경)
            if op == 8:
                break
            if op == 9:
                send(10, data)
            elif op in (1, 2) and data:
                t, body = chr(data[0]), data[1:]
                if t == 'i':
                    os.write(fd, body)
                elif t == 'r':
                    c, r = (int(x) for x in body.decode().split(','))
                    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', max(r, 2), max(c, 2), 0, 0))
    except (OSError, ValueError, socket.timeout):
        pass
    stop.set()
    try:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        os.close(fd)
    except OSError:
        pass
    print(f'{now()} SSH 닫힘 {user} → {dev["name"]}', flush=True)


# =====================================================================
# 콘솔 서버 모의 (12/04) — 개요 화면 우측 패널. 장비 이름만 받아 서버가 PNET 노드 콘솔(telnet)에 붙음
#   host·port 는 inventory/console_map.yml 에만 있고 브라우저에는 이름·표시용 label 만 내려감 (오류 문구에도 포트 안 넣음)
# =====================================================================
def console_map():
    try:
        with open(os.path.join(WORK, 'inventory', 'console_map.yml')) as f:
            return (yaml.safe_load(f) or {}).get('devices') or {}
    except OSError:
        return {}


def api_console_list(user, q):
    m = console_map()
    names = [d['name'] for d in load_inv(True)['devices']]
    return {'devices': [{'name': n, 'label': m[n].get('label', '')} for n in names if n in m]}


def telnet_clean(buf, sock):
    """telnet 협상(IAC) 걸러 내고 거절 응답. 화면에 쓸 바이트만 돌려줌"""
    out, i = bytearray(), 0
    while i < len(buf):
        b = buf[i]
        if b != 255:
            out.append(b)
            i += 1
        elif i + 1 < len(buf) and buf[i + 1] == 255:
            out.append(255)
            i += 2
        elif i + 2 < len(buf) and buf[i + 1] in (251, 252, 253, 254):
            cmd, opt = buf[i + 1], buf[i + 2]
            if cmd == 253:                       # DO → WONT
                sock.sendall(bytes([255, 252, opt]))
            elif cmd == 251:                     # WILL → DONT (에코·SGA 는 받아들임)
                sock.sendall(bytes([255, 253 if opt in (1, 3) else 254, opt]))
            i += 3
        elif i + 1 < len(buf) and buf[i + 1] == 250:      # 부속 협상은 SE 까지 버림
            j = buf.find(bytes([255, 240]), i)
            i = len(buf) if j < 0 else j + 2
        else:
            i += 2
    return bytes(out)


def console_session(h, user, name, ent):
    key = h.headers.get('Sec-WebSocket-Key', '')
    acc = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
    h.wfile.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                   f'Sec-WebSocket-Accept: {acc}\r\n\r\n').encode())
    h.wfile.flush()
    h.close_connection = True
    lock = threading.Lock()

    def send(op, data):
        with lock:
            h.wfile.write(ws_frame(op, data))
            h.wfile.flush()
    try:
        sk = socket.create_connection((ent['host'], int(ent['port'])), timeout=5)
    except OSError:
        send(2, '\r\n\x1b[31m[콘솔 접속 불가 — 노드가 꺼져 있거나 다른 사람이 사용 중일 수 있습니다]\x1b[0m\r\n'.encode())
        send(8, b'')
        print(f'{now()} 콘솔 실패 {user} → {name}', flush=True)
        return
    sk.settimeout(None)
    print(f'{now()} 콘솔 열림 {user} → {name} {h.client_address[0]}', flush=True)
    stop = threading.Event()

    def pump():
        try:
            while not stop.is_set():
                if select.select([sk], [], [], 1)[0]:
                    d = sk.recv(4096)
                    if not d:
                        break
                    d = telnet_clean(d, sk)
                    if d:
                        send(2, d)
        except OSError:
            pass
        stop.set()
        try:
            send(8, b'')
        except OSError:
            pass
    threading.Thread(target=pump, daemon=True).start()
    try:
        sk.sendall(b'\r')                        # 현재 프롬프트가 보이게
    except OSError:
        pass
    h.connection.settimeout(SSH_IDLE_SEC)
    try:
        while not stop.is_set():
            op, data = ws_read(h.rfile)
            if op == 8:
                break
            if op == 9:
                send(10, data)
            elif op in (1, 2) and data and chr(data[0]) == 'i':
                sk.sendall(data[1:].replace(b'\xff', b'\xff\xff'))
    except (OSError, ValueError, socket.timeout):
        pass
    stop.set()
    try:
        sk.close()
    except OSError:
        pass
    print(f'{now()} 콘솔 닫힘 {user} → {name}', flush=True)


class H(BaseHTTPRequestHandler):
    server_version = 'mfo-console/1'

    def send(self, code, body, ctype='application/json', headers=()):
        data = body if isinstance(body, bytes) else (body.encode() if isinstance(body, str)
                                                     else json.dumps(body, ensure_ascii=False, default=list).encode())
        self.send_response(code)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith(('text', 'application/j')) else ''))
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Frame-Options', 'DENY')
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def user(self):
        c = self.headers.get('Cookie', '')
        m = re.search(r'(?:^|;\s*)mfo_s=([\w-]+)', c)
        s = m and sessions.get(m.group(1))
        if s and s['exp'] > time.time():
            return s['user']
        return None

    def body(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > 2_000_000:
            raise ValueError('너무 큼')
        return json.loads(self.rfile.read(n) or b'{}')

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == '/ws/ssh':
            return self.ws_ssh(parse_qs(u.query))
        if u.path == '/ws/console':
            return self.ws_console(parse_qs(u.query))
        if u.path.startswith('/api/'):
            user = self.user()
            if not user:
                return self.send(401, {'error': '로그인 필요'})
            fn = GET.get(u.path)
            if not fn:
                return self.send(404, {'error': '없는 주소'})
            try:
                return self.send(200, fn(user, parse_qs(u.query)))
            except Exception as e:
                return self.send(400, {'error': str(e)})
        name = 'index.html' if u.path in ('/', '/index.html') else u.path.lstrip('/')
        p = os.path.normpath(os.path.join(HERE, 'static', name))
        if not p.startswith(os.path.join(HERE, 'static')) or not os.path.isfile(p):
            return self.send(404, {'error': '없는 주소'})
        with open(p, 'rb') as f:
            self.send(200, f.read(), mimetypes.guess_type(p)[0] or 'application/octet-stream')

    def ws_ssh(self, q):
        user = self.user()
        if not user:
            return self.send(401, {'error': '로그인 필요'})
        origin = urlparse(self.headers.get('Origin', '')).netloc
        if origin != self.headers.get('Host', ''):             # 다른 사이트에서 몰래 여는 것 막기
            return self.send(403, {'error': '거부'})
        if 'websocket' not in self.headers.get('Upgrade', '').lower() or not self.headers.get('Sec-WebSocket-Key'):
            return self.send(400, {'error': '웹소켓 요청이 아님'})
        name = (q.get('dev') or [''])[0]
        dev = next((dict(d, login='admin', pw=DEV_PW) for d in load_inv(True)['devices'] if d['name'] == name), None)
        if not dev:                                              # 관리 서버 3대 (12/04)
            srv = {'MGMT-SRV-CENTRAL': '10.255.0.10', 'MGMT-SRV-A': C.SITES['A'], 'MGMT-SRV-B': C.SITES['B']}
            if name in srv:
                dev = {'name': name, 'mgmt_ip': srv[name], 'login': 'ubuntu', 'pw': SRV_PW}
        if not dev or not dev.get('mgmt_ip'):
            return self.send(404, {'error': '없는 장비'})
        try:
            cols, rows = max(int((q.get('cols') or ['100'])[0]), 20), max(int((q.get('rows') or ['30'])[0]), 5)
        except ValueError:
            cols, rows = 100, 30
        ssh_session(self, user, dev, min(cols, 400), min(rows, 200))

    def ws_console(self, q):
        user = self.user()
        if not user:
            return self.send(401, {'error': '로그인 필요'})
        if urlparse(self.headers.get('Origin', '')).netloc != self.headers.get('Host', ''):
            return self.send(403, {'error': '거부'})
        if 'websocket' not in self.headers.get('Upgrade', '').lower() or not self.headers.get('Sec-WebSocket-Key'):
            return self.send(400, {'error': '웹소켓 요청이 아님'})
        name = (q.get('dev') or [''])[0]
        ent = console_map().get(name)
        if not ent or name not in {d['name'] for d in load_inv(True)['devices']}:
            return self.send(404, {'error': '없는 장비'})
        console_session(self, user, name, ent)

    def do_POST(self):
        u = urlparse(self.path)
        if self.headers.get('X-MFO') != '1':                 # 다른 사이트에서 보낸 요청 막기 (CSRF)
            return self.send(403, {'error': '거부'})
        try:
            b = self.body()
        except ValueError:
            return self.send(400, {'error': 'JSON 형식 아님'})
        if u.path == '/api/login':
            user, pw = str(b.get('user', ''))[:40], str(b.get('password', ''))
            if not check_login(user, pw):
                time.sleep(1)
                print(f'{now()} 로그인 실패 {user} {self.client_address[0]}', flush=True)
                return self.send(401, {'error': '계정 또는 암호가 틀림'})
            tok = secrets.token_urlsafe(32)
            sessions[tok] = {'user': user, 'exp': time.time() + SESSION_HOURS * 3600}
            print(f'{now()} 로그인 {user} {self.client_address[0]}', flush=True)
            return self.send(200, {'user': user}, headers=[('Set-Cookie', f'mfo_s={tok}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_HOURS * 3600}')])
        if u.path == '/api/logout':
            m = re.search(r'mfo_s=([\w-]+)', self.headers.get('Cookie', ''))
            if m:
                sessions.pop(m.group(1), None)
            return self.send(200, {'ok': True}, headers=[('Set-Cookie', 'mfo_s=; Max-Age=0; Path=/')])
        user = self.user()
        if not user:
            return self.send(401, {'error': '로그인 필요'})
        fn = POST.get(u.path)
        if not fn:
            return self.send(404, {'error': '없는 주소'})
        try:
            res = fn(user, b)
            print(f'{now()} {user} {u.path}', flush=True)
            return self.send(200, res)
        except Exception as e:
            return self.send(400, {'error': str(e)})

    def log_message(self, fmt, *a):
        pass


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == 'adduser':
        name = sys.argv[2]
        pw = sys.argv[3] if len(sys.argv) > 3 else getpass.getpass(f'{name} 암호: ')
        adduser(name, pw)
        print(f'계정 {name} 저장 → {USERS}')
        return
    os.makedirs(os.path.join(DATA, 'jobs'), exist_ok=True)
    threading.Thread(target=site_poll, daemon=True).start()
    threading.Thread(target=ztp_poll, daemon=True).start()
    threading.Thread(target=drift_poll, daemon=True).start()
    srv = ThreadingHTTPServer((LISTEN, PORT), H)
    print(f'MFO 콘솔 http://{LISTEN}:{PORT} (정책 {WORK}, 백업 {BACKUPS})', flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
