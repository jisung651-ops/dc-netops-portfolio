#!/usr/bin/env python3
"""mfo-central — 중앙 오케스트레이터 명령 (중앙 서버에서 실행, 표준 라이브러리만)

중앙은 지시만 한다: "정책 버전 X 로 이 플레이북을 실행하라" → 사이트 컨트롤러(A·B, 8443)가 자기 장비에 실행.
사용:
  mfo-central status                                   두 사이트 상태 (정책 버전·실행 중 작업·마지막 작업)
  mfo-central run 01_mgmt_baseline                     전 사이트 미리보기 (기본은 미리보기)
  mfo-central run 01_mgmt_baseline --apply             적용
  mfo-central run 02_tenants_deploy --site B           한 사이트만
  mfo-central run 01_mgmt_baseline --devices B-LF-1,B-SP-1   장비 지정 (사이트는 자동으로 나눔)
  mfo-central run 03_tenants_reclaim --old-commit abc1234 --apply
  mfo-central job B 20261130-143943-B [--log]          사이트 작업 결과 / 전체 로그
  mfo-central backups [--site B] [-n 10]               중앙에 모인 장비 설정 백업 이력 (git)
정책 버전은 기본으로 중앙 원본(/srv/mfo/mfo.git main)의 최신 커밋 — 모든 사이트가 같은 버전으로 실행.
기록: /opt/mfo/logs/central_jobs.tsv
"""
import argparse, datetime, json, os, ssl, subprocess, sys, threading, time, urllib.error, urllib.request

SITES = {'A': '10.255.1.10', 'B': '10.255.2.10'}
PORT = 8443
TOKEN_FILE = '/etc/mfo/token'
REPO = '/srv/mfo/mfo.git'
BACKUPS = '/srv/mfo/backups.git'
LOG = '/opt/mfo/logs/central_jobs.tsv'
CERT = '/etc/mfo/site_{}.crt'

# 사이트 서버에서 실행하면 로컬 모드: 자기 사이트만, 정책 버전은 로컬 사본 기준 (중앙 장애 시 직접 운영)
LOCAL = None
if os.path.exists('/etc/mfo/site.env'):
    env = dict(l.strip().split('=', 1) for l in open('/etc/mfo/site.env') if '=' in l)
    LOCAL = env['MFO_SITE']
    SITES = {LOCAL: env['MFO_LISTEN']}
    REPO, BACKUPS, CERT = '/opt/mfo', '/opt/mfo-backups', '/etc/mfo/site.crt'


def token():
    return open(TOKEN_FILE).read().strip()


def call(site, method, path, body=None, timeout=10):
    """사이트 API 호출 → (HTTP 코드, 응답). 연결 안 되면 (0, 이유)"""
    ctx = ssl.create_default_context(cafile=CERT.format(site))
    req = urllib.request.Request(f'https://{SITES[site]}:{PORT}{path}', method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Authorization': f'Bearer {token()}', 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if r.headers.get_content_type() == 'application/json' else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw
    except Exception as e:                       # 연결 거부·시간 초과·관리망 단절
        return 0, str(getattr(e, 'reason', e))


def head(ref='main'):
    r = subprocess.run(['git', '-C', REPO, 'rev-parse', '--short', ref], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f'중앙 원본에서 버전을 못 읽음: {r.stderr.strip()}')
    return r.stdout.strip()


def ts():
    return datetime.datetime.now().strftime('%H:%M:%S')


# ---------------------------------------------------------------- status
def cmd_status(a):
    if LOCAL:
        print(f'[로컬 모드] 사이트 {LOCAL} 서버에서 실행 — 자기 사이트만')
    print(f"{'로컬 사본' if LOCAL else '중앙 원본'} 정책 버전: {head()}")
    print(f"{'사이트':<6}{'연결':<8}{'사본 버전':<11}{'장비':<6}{'실행 중':<22}마지막 작업")
    for s in SITES:
        code, d = call(s, 'GET', '/status')
        if code != 200:
            print(f"{s:<6}{'안 됨':<8}{'-':<11}{'-':<6}{'-':<22}{d if isinstance(d, str) else d.get('error')}")
            continue
        last = d.get('last') or {}
        last_s = f"{last.get('id')} {last.get('playbook')} {last.get('state')}" if last else '-'
        run = (d.get('running') or {}).get('id') or '-'
        print(f"{s:<6}{'정상':<8}{d['commit']:<11}{len(d['devices']):<6}{run:<22}{last_s}")


# ---------------------------------------------------------------- run
def cmd_run(a):
    commit = a.commit or head()
    targets = {}                                 # 사이트 → 장비 목록 (None = 사이트 전체)
    sites = list(SITES) if a.site in (None, 'all') else [x.strip().upper() for x in a.site.split(',')]
    if a.devices:
        want = [x.strip() for x in a.devices.split(',') if x.strip()]
        owner, down = {}, []
        for s in sites:
            code, d = call(s, 'GET', '/status')
            if code == 200:
                for dev in d['devices']:
                    owner[dev] = s
            else:
                down.append(f'{s}({d if isinstance(d, str) else d.get("error")})')
        unknown = [x for x in want if x not in owner]
        if unknown:
            sys.exit(f'[{ts()}] 지시 못 함: {", ".join(unknown)} — '
                     + (f'연결 안 되는 사이트 {", ".join(down)}. 그 사이트 서버에서 로컬 모드로 실행 가능 (mfo-central run ...)'
                        if down else '어느 사이트 장비도 아님'))
        for x in want:
            targets.setdefault(owner[x], []).append(x)
    else:
        targets = {s: None for s in sites}

    mode = '적용' if a.apply else '미리보기'
    reason = ' '.join((a.reason or '').split())[:100]
    if a.apply and a.playbook != '04_backup' and not reason:      # 장비를 바꾸는 적용은 변경 사유 필수 (12/02)
        print('[중단] 적용에는 --reason "티켓 번호 · 이유" 가 필요합니다 (작업 기록에 남음)')
        return 2
    if LOCAL:
        print(f'[로컬 모드] 사이트 {LOCAL} 서버에서 직접 실행 (중앙 거치지 않음)')
    print(f'[{ts()}] 지시: {a.playbook} {mode}, 정책 {commit}, 사이트 {", ".join(targets)}'
          + (f', 장비 {a.devices}' if a.devices else ''))
    body = {'playbook': a.playbook, 'check': not a.apply, 'commit': commit,
            'operator': a.operator or os.environ.get('MFO_OPERATOR') or os.environ.get('USER', 'central')}
    if a.old_commit:
        body['old_commit'] = a.old_commit
    jobs, results = {}, {}
    for s, devs in targets.items():
        code, d = call(s, 'POST', '/jobs', dict(body, devices=devs) if devs else body)
        if code == 202:
            jobs[s] = d['id']
            print(f'[{ts()}] 사이트 {s}: 접수 {d["id"]}')
        else:
            results[s] = {'state': '지시 실패', 'error': d if isinstance(d, str) else d.get('error'), 'http': code}
            print(f'[{ts()}] 사이트 {s}: 지시 실패 ({code or "연결 안 됨"}) {results[s]["error"]}')

    def wait(s, jid):
        t0, misses = time.time(), 0
        while time.time() - t0 < a.timeout:
            time.sleep(3)
            code, d = call(s, 'GET', f'/jobs/{jid}')
            if code != 200:
                misses += 1
                if misses == 5:
                    print(f'[{ts()}] 사이트 {s}: 응답 없음 — 계속 기다림 (사이트에서는 실행이 이어짐)')
                continue
            if d['state'] != 'running':
                results[s] = d
                print(f'[{ts()}] 사이트 {s}: 끝 ({d["state"]}, {int(time.time() - t0)}초)')
                return
        results[s] = {'state': '시간 초과', 'id': jid}

    th = [threading.Thread(target=wait, args=(s, j)) for s, j in jobs.items()]
    [t.start() for t in th]
    [t.join() for t in th]

    # 결과 표
    print()
    print(f"{'사이트':<6}{'장비':<14}{'결과':<12}{'ok':>4}{'변경':>6}{'실패':>6}{'접속실패':>8}")
    bad = 0
    for s in targets:
        r = results.get(s, {})
        res = r.get('result') or {}
        if not res:
            bad += 1
            print(f"{s:<6}{'-':<14}{r.get('state', '?'):<12}  {r.get('error', '')}")
            continue
        for dev, v in sorted(res.items()):
            if v['failed'] or v['unreachable']:
                st = '실패'; bad += 1
            else:
                st = ('바뀔 예정' if not a.apply else '변경함') if v['changed'] else '변경 없음'
            print(f"{s:<6}{dev:<14}{st:<12}{v['ok']:>4}{v['changed']:>6}{v['failed']:>6}{v['unreachable']:>8}")
        if r.get('source'):
            print(f"{'':<6}{'(정책)':<14}{r.get('commit')} {r['source']}")
        if r.get('backup'):
            print(f"{'':<6}{'(백업)':<14}{r['backup']}")
    print()
    print(f'요약: {mode} {"성공" if not bad else f"문제 {bad}건"} — 사이트 결과 상세: mfo-central job <사이트> <작업ID> --log')

    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as f:
            for s in targets:
                r = results.get(s, {})
                f.write('\t'.join([datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), body['operator'], a.playbook, mode,
                                   s, r.get('id') or jobs.get(s, '-'), r.get('state', '?'), commit,
                                   ','.join(r.get('changed') or []) or '-', r.get('backup', '-'), reason or '-']) + '\n')
    except OSError as e:
        print(f'(기록 실패: {e})')
    sys.exit(1 if bad else 0)


# ---------------------------------------------------------------- job / backups
def cmd_job(a):
    s = a.site.upper()
    code, d = call(s, 'GET', f'/jobs/{a.id}' + ('/log' if a.log else ''))
    if code != 200:
        sys.exit(f'{code or "연결 안 됨"}: {d}')
    if a.log:
        print(d)
    else:
        d.pop('log_tail', None)
        print(json.dumps(d, ensure_ascii=False, indent=1))


def cmd_backups(a):
    sites = list(SITES) if not a.site else [a.site.upper()]
    for s in sites:
        print(f'== 사이트 {s} (backups.git 브랜치 site-{s})')
        r = subprocess.run(['git', '-C', BACKUPS, 'log', 'HEAD' if LOCAL else f'site-{s}', f'-n{a.n}', '--format=%h %ad %s', '--date=format:%m/%d %H:%M',
                            '--stat=80'], capture_output=True, text=True)
        print(r.stdout.strip() or f'(아직 없음) {r.stderr.strip()}')


def main():
    ap = argparse.ArgumentParser(prog='mfo-central', description='MFO 중앙 오케스트레이터 — 지시만, 실행은 사이트 컨트롤러')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status')
    r = sub.add_parser('run')
    r.add_argument('playbook')
    r.add_argument('--apply', action='store_true', help='적용 (없으면 미리보기)')
    r.add_argument('--site', help='A, B, A,B, all (기본 all)')
    r.add_argument('--devices', help='장비 이름 쉼표로')
    r.add_argument('--commit', help='정책 버전 (기본: 중앙 원본 최신)')
    r.add_argument('--old-commit', help='회수(03) 때 이전 정책 버전')
    r.add_argument('--operator')
    r.add_argument('--reason', help='변경 사유 (티켓 번호 · 이유). 적용(--apply)에는 필수, 04_backup 제외 (12/02)')
    r.add_argument('--timeout', type=int, default=1800)
    j = sub.add_parser('job')
    j.add_argument('site'); j.add_argument('id'); j.add_argument('--log', action='store_true')
    b = sub.add_parser('backups')
    b.add_argument('--site'); b.add_argument('-n', type=int, default=10)
    a = ap.parse_args()
    {'status': cmd_status, 'run': cmd_run, 'job': cmd_job, 'backups': cmd_backups}[a.cmd](a)


if __name__ == '__main__':
    main()
