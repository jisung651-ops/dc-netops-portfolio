#!/usr/bin/env python3
"""중앙 git 원본 + 사이트 서버 정책 사본 설치 (맥에서 실행, 다시 실행해도 됨)

하는 일
  1. 중앙(10.99.34.111): git 전용 계정 mfogit(git-shell), 원본 저장소 /srv/mfo/mfo.git
  2. 지금 mfo/ 폴더를 중앙 원본에 올림 (publish)
  3. 사이트 서버 A·B: 전용 ssh 키 → 중앙 mfogit 에 등록 → /opt/mfo 에 clone (ansible·paramiko 설치)
  4. 중앙: 백업 저장소 /srv/mfo/backups.git, 중앙 사본 /opt/mfo, 명령 /usr/local/bin/mfo-central
  5. 사이트 컨트롤러(site/site_api.py) 서비스 mfo-site: 관리 IP:8443, HTTPS 자체 서명, 토큰(중앙 /etc/mfo/token 과 같음)
  6. 중앙 웹 콘솔(console/console.py) 서비스 mfo-console: 강의실 IP 10.99.34.111:8080, 계정 파일 /etc/mfo/console_users.json
     (처음 설치 때 admin / CHANGE_ME 생성). 콘솔이 정책을 커밋해 원본에 올리도록 원본 저장소를 mfogit 그룹 공유로 둠
정책 파일(policy/tenants.yml)은 11/30부터 콘솔이 원본 — 게시해도 원본의 정책 파일은 덮어쓰지 않는다.
  맥 정책 파일로 덮어쓰기: --push-policy / 원본 정책을 맥으로 받기: --pull-policy
설계: 관리망_구성도_초안 6장 "정책 파일 동기화: 중앙 git 원본 → 사이트 서버" (중앙 방화벽 22번은 사이트 서버 주소만 허용)
사용: tools 폴더에서  python central_setup.py          # 전부
      python central_setup.py --publish-only          # 코드 올리기만 (정책 파일은 원본 것 유지) + 콘솔 재시작
      python central_setup.py --pull-policy           # 원본 정책 파일을 맥 mfo/policy/tenants.yml 로 받기만
      python central_setup.py --ztp                   # 코드 올리기 + 사이트 컨트롤러 새 코드로 재시작
                                                      #  + ZTP 후보가 있는 사이트 서버에 dnsmasq(DHCP)·방화벽 (12/01)
"""
import argparse, io, os, subprocess, sys, tarfile, time
import paramiko

HERE = os.path.dirname(os.path.abspath(__file__))
MFO = os.path.dirname(HERE)
PW = 'CHANGE_ME'
CENTRAL = {'name': 'MGMT-SRV-CENTRAL', 'ssh': '10.99.34.111', 'mgmt': '10.255.0.10'}
SITES = [{'name': 'MGMT-SRV-A', 'ssh': '10.99.34.112', 'mgmt': '10.255.1.10', 'site': 'A'},
         {'name': 'MGMT-SRV-B', 'ssh': '10.99.34.113', 'mgmt': '10.255.2.10', 'site': 'B'}]
API_PORT = 8443   # servers.yml mfo_api_port (사이트 방화벽: 중앙 10.255.0.10 에서만)
REPO = '/srv/mfo/mfo.git'
EXCLUDE = ('out', 'logs', 'backups', '__pycache__', '.git')


def conn(ip):
    c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(ip, username='ubuntu', password=PW, look_for_keys=False, allow_agent=False, timeout=10)
    return c


def run(c, cmd, sudo=False, check=True, quiet=False):
    if sudo:
        cmd = f"echo '{PW}' | sudo -S -p '' bash -c {sh_quote(cmd)}"
    _, o, e = c.exec_command(cmd)
    out = o.read().decode(); err = e.read().decode(); rc = o.channel.recv_exit_status()
    if not quiet and (out.strip() or err.strip()):
        print((out + err).rstrip())
    if check and rc != 0:
        raise SystemExit(f'실패(rc={rc}): {cmd[:120]}\n{err}')
    return out.strip()


def sh_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def tree_tar():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as t:
        for root, dirs, files in os.walk(MFO):
            dirs[:] = [d for d in dirs if d not in EXCLUDE]
            for f in files:
                if f.endswith('.pyc') or f == '.DS_Store':
                    continue
                p = os.path.join(root, f)
                t.add(p, arcname=os.path.relpath(p, MFO), filter=lambda ti: (setattr(ti, 'uid', 0) or setattr(ti, 'gid', 0) or ti))
    return buf.getvalue()


def setup_central(c):
    print('== 중앙: git 전용 계정·원본 저장소')
    run(c, 'grep -q git-shell /etc/shells || echo /usr/bin/git-shell >> /etc/shells', sudo=True)
    run(c, 'id mfogit >/dev/null 2>&1 || useradd -r -m -d /srv/mfo -s /usr/bin/git-shell mfogit', sudo=True)
    run(c, f'test -d {REPO} || sudo -u mfogit git init --bare -b main {REPO}', sudo=True)
    run(c, 'test -d /srv/mfo/backups.git || sudo -u mfogit git init -q --bare -b main /srv/mfo/backups.git', sudo=True)
    run(c, 'chmod 755 /srv/mfo', sudo=True)          # 중앙 ubuntu 가 원본·백업을 읽도록 (.ssh 는 700 유지)
    # 콘솔(ubuntu)이 정책 커밋을 원본에 올릴 수 있게: mfogit 그룹 공유 저장소
    run(c, f'usermod -aG mfogit ubuntu; sudo -u mfogit git -C {REPO} config core.sharedRepository group; '
           f'chgrp -R mfogit {REPO}; chmod -R g+rwX {REPO}; find {REPO} -type d -exec chmod g+s {{}} +', sudo=True)
    run(c, 'git config --global --get-all safe.directory | grep -qx /srv/mfo/mfo.git || git config --global --add safe.directory /srv/mfo/mfo.git; '
           'git config --global --get-all safe.directory | grep -qx /srv/mfo/backups.git || git config --global --add safe.directory /srv/mfo/backups.git', quiet=True)
    run(c, 'install -d -m 700 -o mfogit -g mfogit /srv/mfo/.ssh; touch /srv/mfo/.ssh/authorized_keys; '
           'chown mfogit:mfogit /srv/mfo/.ssh/authorized_keys; chmod 600 /srv/mfo/.ssh/authorized_keys', sudo=True)


def publish(c, push_policy=False):
    print('== 중앙: 코드 올리기 (publish)' + (' — 정책 파일도 맥 것으로' if push_policy else ' — 정책 파일은 원본 것 유지'))
    keep = '' if push_policy else 'git cat-file -e HEAD:policy/tenants.yml 2>/dev/null && git checkout HEAD -- policy/tenants.yml || true'
    data = tree_tar()
    s = c.open_sftp()
    with s.open('/tmp/mfo_publish.tgz', 'wb') as f:
        f.write(data)
    s.close()
    stamp = time.strftime('%Y-%m-%d %H:%M:%S')
    script = f'''set -e
W=$(mktemp -d); cd $W
git clone -q {REPO} work 2>/dev/null || git clone -q {REPO} work
cd work
git rm -rq --cached . 2>/dev/null || true
find . -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {{}} +
tar xzf /tmp/mfo_publish.tgz -C .
{keep}
printf 'out/\\nlogs/\\nbackups/\\n__pycache__/\\n' > .gitignore
git add -A
git -c user.name=mfo-central -c user.email=mfo@mgmt.lab commit -q -m "정책 게시 {stamp}" || echo "변경 없음"
git push -q origin HEAD:main
git log -1 --format="원본 최신 커밋 %h %s"
cd /; rm -rf $W'''
    run(c, f'sudo -u mfogit bash -c {sh_quote(script)}', sudo=True)
    run(c, 'rm -f /tmp/mfo_publish.tgz', quiet=True)
    # 중앙 사본 (/opt/mfo: mfo-central 명령이 여기서 돎) — 게시할 때마다 최신으로
    run(c, 'install -d -o ubuntu -g ubuntu /opt/mfo', sudo=True)
    run(c, f'cd /opt/mfo && if [ -d .git ]; then git pull -q origin main; else git clone -q {REPO} . ; fi', quiet=True)
    run(c, "printf '#!/bin/sh\\nexec /usr/bin/python3 /opt/mfo/central/mfo_central.py \"$@\"\\n' > /usr/local/bin/mfo-central; "
           'chmod 755 /usr/local/bin/mfo-central', sudo=True)


def setup_site(c, name, central_pub_ip):
    print(f'== {name}: 키·clone·패키지')
    run(c, 'test -f ~/.ssh/id_mfo || ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/id_mfo -C "mfo-site"', quiet=True)
    pub = run(c, 'cat ~/.ssh/id_mfo.pub', quiet=True)
    run(c, 'DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-paramiko python3-yaml python3-jinja2 ansible git >/dev/null', sudo=True)
    cfg = (f'Host mfo-central\n  HostName {central_pub_ip}\n  User mfogit\n  IdentityFile ~/.ssh/id_mfo\n'
           '  IdentitiesOnly yes\n  StrictHostKeyChecking accept-new\n'
           '  ConnectTimeout 5\n')          # 중앙이 안 되면 빨리 포기하고 로컬 사본으로 (11/30 시험에서 120초 걸림)
    run(c, f"mkdir -p ~/.ssh && grep -q 'Host mfo-central' ~/.ssh/config 2>/dev/null || printf {sh_quote(cfg)} >> ~/.ssh/config; "
           "grep -q 'ConnectTimeout' ~/.ssh/config || sed -i '/StrictHostKeyChecking accept-new/a\\  ConnectTimeout 5' ~/.ssh/config; "
           "chmod 600 ~/.ssh/config", quiet=True)
    return pub


def clone_site(c, name):
    run(c, 'sudo -n true 2>/dev/null; echo ok >/dev/null', check=False, quiet=True)
    run(c, 'install -d -o ubuntu -g ubuntu /opt/mfo /opt/mfo-backups', sudo=True)   # mfo-backups: 백업 → 중앙 backups.git
    run(c, 'cd /opt/mfo && if [ -d .git ]; then git pull -q origin main; else git clone -q mfo-central:/srv/mfo/mfo.git . ; fi; '
           'git log -1 --format="사본 커밋 %h %s"; ls')


UNIT = '''[Unit]
Description=MFO site controller (중앙 지시 → 자기 사이트 Ansible 실행)
After=network-online.target
Wants=network-online.target

[Service]
User=ubuntu
EnvironmentFile=/etc/mfo/site.env
WorkingDirectory=/opt/mfo
ExecStart=/usr/bin/python3 /opt/mfo/site/site_api.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
'''


def central_token(cc):
    run(cc, 'install -d -m 755 /etc/mfo; test -s /etc/mfo/token || (openssl rand -hex 24 > /etc/mfo/token); '
            'chown ubuntu:ubuntu /etc/mfo/token; chmod 600 /etc/mfo/token', sudo=True)
    return run(cc, 'cat /etc/mfo/token', quiet=True)


def install_site_api(c, s, token):
    print(f"== {s['name']}: 사이트 컨트롤러 (mfo-site, {s['mgmt']}:{API_PORT})")
    env = (f"MFO_SITE={s['site']}\nMFO_LISTEN={s['mgmt']}\nMFO_PORT={API_PORT}\nMFO_TOKEN_FILE=/etc/mfo/token\n"
           "MFO_CERT=/etc/mfo/site.crt\nMFO_KEY=/etc/mfo/site.key\n")
    run(c, 'install -d -m 755 /etc/mfo; '
           f"printf '%s' {sh_quote(token)} > /etc/mfo/token; chown ubuntu:ubuntu /etc/mfo/token; chmod 600 /etc/mfo/token; "
           f"printf {sh_quote(env)} > /etc/mfo/site.env; "
           "test -s /etc/mfo/site.crt || openssl req -x509 -newkey rsa:2048 -nodes -days 365 "
           f"-subj '/CN={s['name']}' -addext 'subjectAltName=IP:{s['mgmt']}' "
           "-keyout /etc/mfo/site.key -out /etc/mfo/site.crt 2>/dev/null; "
           "chown ubuntu:ubuntu /etc/mfo/site.key /etc/mfo/site.crt; chmod 600 /etc/mfo/site.key; "
           f"printf {sh_quote(UNIT)} > /etc/systemd/system/mfo-site.service; "
           "systemctl daemon-reload; systemctl enable -q mfo-site; systemctl restart mfo-site; "
           # 사이트에서도 같은 명령 (로컬 모드: 중앙 장애 시 직접 실행)
           "printf '#!/bin/sh\\nexec /usr/bin/python3 /opt/mfo/central/mfo_central.py \"$@\"\\n' > /usr/local/bin/mfo-central; "
           "chmod 755 /usr/local/bin/mfo-central", sudo=True)
    # 중앙이 사이트 인증서를 믿도록 중앙에 보관 (자체 서명 → 고정 인증서로 검증)
    return run(c, 'cat /etc/mfo/site.crt', quiet=True)


CONSOLE_UNIT = f'''[Unit]
Description=MFO web console (central)
After=network-online.target

[Service]
User=ubuntu
Group=ubuntu
SupplementaryGroups=mfogit
WorkingDirectory=/opt/mfo
Environment=MFO_CONSOLE_LISTEN={CENTRAL['ssh']}
Environment=MFO_CONSOLE_PORT=8080
ExecStart=/usr/bin/python3 /opt/mfo/console/console.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
'''


def install_console(c):
    print(f"== 중앙: 웹 콘솔 (mfo-console, http://{CENTRAL['ssh']}:8080)")
    run(c, 'install -d -o ubuntu -g ubuntu /var/lib/mfo-console; install -d -m 755 /etc/mfo; '
           f"printf {sh_quote(CONSOLE_UNIT)} > /etc/systemd/system/mfo-console.service; systemctl daemon-reload; systemctl enable -q mfo-console",
        sudo=True)
    run(c, 'test -s /etc/mfo/console_users.json || (cd /opt/mfo && MFO_CONSOLE_USERS=/etc/mfo/console_users.json '
           'python3 console/console.py adduser admin CHANGE_ME); chown ubuntu:ubuntu /etc/mfo/console_users.json; chmod 600 /etc/mfo/console_users.json',
        sudo=True)
    run(c, 'systemctl restart mfo-console; sleep 2; systemctl is-active mfo-console', sudo=True)


ZTP_POOL = ('200', '209')         # 관리 존 임시 IP 풀 (장비 관리 IP 규칙 .1~.78 과 겹치지 않음)


def ztp_conf(s, nic):
    net = s['mgmt'].rsplit('.', 1)[0]
    return (f"# MFO ZTP (central_setup.py --ztp 가 만듦, 12/01) — 관리 존 {net}.0/24 에서 새 Arista 에 임시 IP + 부트 파일\n"
            "port=0\n"                                        # DNS 끔 (systemd-resolved 와 충돌 방지)
            f"interface={nic}\nbind-interfaces\n"
            f"dhcp-range={net}.{ZTP_POOL[0]},{net}.{ZTP_POOL[1]},255.255.255.0,15m\n"
            f"dhcp-option=option:router,{net}.1\n"
            f"dhcp-option-force=67,\"http://{s['mgmt']}:8081/ztp/bootstrap\"\n"
            "log-dhcp\n")


def install_ztp(c, s):
    print(f"== {s['name']}: ZTP — dnsmasq DHCP (풀 .{ZTP_POOL[0]}~.{ZTP_POOL[1]}), 장비용 HTTP {s['mgmt']}:8081, 방화벽")
    nic = run(c, f"ip -o -4 addr show | awk '$4 ~ /^{s['mgmt']}\\// {{print $2}}'", quiet=True)
    if not nic:
        raise SystemExit(f"{s['name']}: 관리 IP {s['mgmt']} 를 가진 NIC 를 못 찾음")
    net = s['mgmt'].rsplit('.', 1)[0]
    run(c, 'install -d -o ubuntu -g ubuntu /var/lib/mfo-ztp; '
           'dpkg -s dnsmasq >/dev/null 2>&1 || DEBIAN_FRONTEND=noninteractive apt-get install -y -q dnsmasq >/dev/null 2>&1 || true; '
           f"printf {sh_quote(ztp_conf(s, nic))} > /etc/dnsmasq.d/mfo-ztp.conf; "
           'systemctl enable -q dnsmasq; systemctl restart dnsmasq; sleep 1; '
           f"ufw allow in on {nic} to any port 67 proto udp comment 'MFO ZTP DHCP' >/dev/null; "
           f"ufw allow in on {nic} from {net}.0/24 to {s['mgmt']} port 8081 proto tcp comment 'MFO ZTP HTTP' >/dev/null; "
           'echo "dnsmasq $(systemctl is-active dnsmasq)"; ss -lunp | grep -c ":67 " | sed "s/^/DHCP 67 수신 소켓 /"', sudo=True)


def restart_site(c, s):
    run(c, 'cd /opt/mfo && git fetch -q origin main && git reset -q --hard origin/main && git log -1 --format="사본 %h %s"')
    run(c, f"systemctl restart mfo-site; sleep 2; echo \"mfo-site $(systemctl is-active mfo-site)\"; ss -ltn | grep -E ':(8443|8081) ' | awk '{{print $4}}'", sudo=True)


def pull_policy(c):
    text = run(c, f'git -C {REPO} show main:policy/tenants.yml', quiet=True)
    dst = os.path.join(MFO, 'policy', 'tenants.yml')
    tmp = dst + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    os.replace(tmp, dst)
    print(f'원본 정책 → {dst} (맥 git 에서 차이 확인 후 커밋)')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--publish-only', action='store_true')
    ap.add_argument('--push-policy', action='store_true', help='원본의 정책 파일도 맥 것으로 덮어씀 (콘솔에서 고친 내용이 사라짐)')
    ap.add_argument('--pull-policy', action='store_true', help='원본 정책 파일을 맥으로 받기만')
    ap.add_argument('--ztp', action='store_true', help='코드 올리기 + 사이트 컨트롤러 재시작 + ZTP 후보 사이트에 DHCP 설치')
    a = ap.parse_args()
    cc = conn(CENTRAL['ssh'])
    if a.pull_policy:
        return pull_policy(cc)
    setup_central(cc)
    publish(cc, a.push_policy)
    if a.ztp:
        import yaml
        with open(os.path.join(MFO, 'inventory', 'devices.yml'), encoding='utf-8') as f:
            ztp_sites = {d['site'] for d in yaml.safe_load(f)['devices'] if d.get('ztp') == 'pending'}
        for s in SITES:
            c = conn(s['ssh'])
            print(f"== {s['name']}: 새 코드로 사이트 컨트롤러 재시작")
            restart_site(c, s)
            if s['site'] in ztp_sites:
                install_ztp(c, s)
        run(cc, 'systemctl restart mfo-console; sleep 2; echo "mfo-console $(systemctl is-active mfo-console)"', sudo=True)
        return
    if a.publish_only:
        run(cc, 'systemctl is-enabled -q mfo-console && systemctl restart mfo-console || true', sudo=True)
        return
    # 사이트는 관리망 주소로 중앙에 접속 (방화벽: 중앙 22번은 사이트 서버 관리 IP에서만 허용)
    for s in SITES:
        c = conn(s['ssh'])
        pub = setup_site(c, s['name'], CENTRAL['mgmt'])
        line = f'no-port-forwarding,no-agent-forwarding,no-pty {pub}'
        run(cc, f"grep -qF {sh_quote(pub)} /srv/mfo/.ssh/authorized_keys || echo {sh_quote(line)} >> /srv/mfo/.ssh/authorized_keys", sudo=True)
        clone_site(c, s['name'])
        s['_c'] = c
    token = central_token(cc)
    for s in SITES:
        crt = install_site_api(s['_c'], s, token)
        run(cc, f"printf '%s' {sh_quote(crt)} > /etc/mfo/site_{s['site']}.crt", sudo=True)
    install_console(cc)


if __name__ == '__main__':
    main()
