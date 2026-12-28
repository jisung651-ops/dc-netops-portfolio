"""컨트롤러 어플라이언스 OVA 만들기 (인터넷 되는 부트스트랩 호스트에서).

  build  : 노드 하나 찍기 → 컨트롤러 소프트웨어·앱 이미지·노드 이미지 넣기 → 봉인 → 전원 끔
  export : 그 VM 을 OVF 로 내보내 MAC·guestinfo·labkit 주석을 지우고 제품 정보를 넣어 OVA 하나로 묶음

받은 쪽은 ESXi 에서 OVA 를 배포하고 켜기만 하면 된다. VM 콘솔에 주소·설정 코드가 뜨고,
포털 첫 화면(setup)에서 ESXi·풀·암호를 넣으면 OVA 안 노드 이미지를 데이터스토어로 가져온다.
"""
import hashlib
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

from . import __version__, controller, nodes
from .esxi import Esxi, EsxiError

PRODUCT = "labkit controller"
APPLIANCE_SIZE = {"cpu": 4, "mem": 8192, "disk": 25}     # 디스크 하나 (OVA 를 단순하게)

# 봉인: 이 VM 을 찍어낸 흔적(설정·키·주소·로그)을 지운다. 첫 부팅에 firstboot 가 새로 만든다.
SEAL = r"""
set -e
systemctl stop labkit-web labkit-console labkit-monitor 2>/dev/null || true
# 관제 컨테이너·자료는 지움 (첫 부팅에 labkit-monitor 가 새로 띄움)
docker rm -f labkit-prometheus labkit-grafana >/dev/null 2>&1 || true
docker volume rm labkit-prom labkit-grafana >/dev/null 2>&1 || true
rm -rf /var/lib/labkit/monitor /var/lib/labkit/fabrics
rm -f /etc/labkit/labkit.yml /etc/labkit/secret.env /etc/labkit/*.tmp /etc/labkit/node.json
rm -rf /etc/labkit/fabrics /etc/labkit/fabric.json      # 패브릭 정의 · PNET 접속 정보
rm -rf /etc/labkit/tls          # 포털 인증서·키: 배포된 VM 마다 첫 부팅에 새로 만든다
rm -f /var/lib/labkit/setup-code /var/lib/labkit/ready
rm -rf /var/lib/labkit/.ssh /var/lib/labkit/.cache
rm -rf /var/lib/labkit/platform  # 포털 사용자 · 세션 키 · 비밀 열쇠(secret.key) · 감사 · 작업 기록: 첫 부팅에 새로
install -d -m 755 -o labkit -g labkit /var/lib/labkit/platform /var/lib/labkit/platform/upgrade   # 업그레이드 path 유닛이 보는 폴더
# 네트워크: DHCP 를 '선택'으로 (DHCP 없는 망에서 부팅이 2분씩 기다리지 않게). 고정 IP 는 콘솔 메뉴에서
rm -f /etc/netplan/*.yaml /etc/cloud/cloud.cfg.d/99-labkit-console-network.cfg
cat > /etc/netplan/50-labkit-appliance.yaml <<'NP'
network:
  version: 2
  ethernets:
    lk-any:
      match: {name: "en*"}
      dhcp4: true
      optional: true
NP
chmod 600 /etc/netplan/50-labkit-appliance.yaml
printf 'network: {config: disabled}\n' > /etc/cloud/cloud.cfg.d/96-labkit-appliance-network.cfg
# 콘솔 화면에 부팅 메시지가 섞이지 않게: systemd 상태 줄·cloud-init 출력·커널 메시지 줄이기
mkdir -p /etc/systemd/system.conf.d
printf '[Manager]\nShowStatus=no\n' > /etc/systemd/system.conf.d/90-labkit-quiet.conf
printf 'output: {all: ">> /var/log/cloud-init-output.log"}\nssh:\n  emit_keys_to_console: false\n' > /etc/cloud/cloud.cfg.d/97-labkit-appliance-quiet.cfg
printf 'GRUB_CMDLINE_LINUX_DEFAULT="quiet loglevel=3"\n' > /etc/default/grub.d/90-labkit.cfg
update-grub >/dev/null 2>&1
printf 'preserve_hostname: true\n' > /etc/cloud/cloud.cfg.d/95-labkit-appliance.cfg
echo labkit-controller > /etc/hostname
sed -i '/127.0.1.1/d' /etc/hosts; echo '127.0.1.1 labkit-controller' >> /etc/hosts
rm -f /etc/sudoers.d/90-cloud-init-users
cloud-init clean --logs --machine-id
rm -f /etc/ssh/ssh_host_*
rm -f /root/.bash_history /home/*/.bash_history /root/.ssh/known_hosts /home/*/.ssh/known_hosts
rm -f /home/*/.ssh/authorized_keys /root/.ssh/authorized_keys
passwd -l ubuntu >/dev/null
rm -rf /var/log/installer /var/crash/* /tmp/* /var/tmp/*
rm -f /var/log/*.gz /var/log/*.[0-9] /var/log/*/*.gz /var/log/*/*.[0-9]
journalctl --rotate >/dev/null 2>&1; journalctl --vacuum-time=1s >/dev/null 2>&1 || true
rm -rf /var/log/journal/*
for f in $(find /var/log -type f); do : > "$f"; done
apt-get -qq clean
fstrim -a >/dev/null 2>&1 || true
sync
"""


def _ssh_cmd(cfg, ip, command):
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
           "-o", "LogLevel=ERROR"]
    if cfg.ssh_private_key:
        cmd += ["-i", cfg.ssh_private_key]
    return cmd + [f"{cfg.ssh_user}@{ip}", command]


def _push_file(cfg, ip, src, dst):
    """큰 파일을 메모리에 올리지 않고 SSH 로 흘려보낸 뒤 sha256 으로 확인"""
    h = hashlib.sha256()
    with open(src, "rb") as fh:
        p = subprocess.Popen(_ssh_cmd(cfg, ip, f"sudo sh -c 'cat > {dst}.part && mv {dst}.part {dst}'"),
                             stdin=subprocess.PIPE)
        for chunk in iter(lambda: fh.read(4 << 20), b""):
            h.update(chunk)
            p.stdin.write(chunk)
        p.stdin.close()
        if p.wait():
            raise RuntimeError(f"{src} 보내기 실패")
    got = controller._sh(cfg, ip, f"sudo sha256sum {dst}", timeout=600).split()[0]
    if got != h.hexdigest():
        raise RuntimeError(f"{dst} 해시 다름")
    return got


def build(cfg, name, ip, images, apps=None, log=print):
    esx = Esxi(cfg)
    for img in images:
        if not Path(img).is_file():
            raise ValueError(f"노드 이미지 파일 없음: {img}")
    p = nodes.plan(cfg, name, "controller", ip=ip, esx=esx, outside_pool=True, **APPLIANCE_SIZE)
    log(f"[a1] 빌드용 노드 {p['vm']} ({p['ip']})")
    r = nodes.create(cfg, p, esx=esx, log=log)
    if not r.get("ok"):
        raise RuntimeError(f"빌드용 노드 준비 실패: {r.get('detail')}")
    log("[a2] 컨트롤러 소프트웨어")
    controller.prepare(cfg, p["ip"], log=log)
    log("[a3] 앱 이미지 → 내장 저장소")
    controller.sync_apps(cfg, p["ip"], apps, log=log)
    for img in images:
        dst = f"/opt/labkit/images/{Path(img).name}"
        log(f"[a4] 노드 이미지 {Path(img).name} 넣기")
        _push_file(cfg, p["ip"], img, dst)
    used = controller._sh(cfg, p["ip"], "df -h / | tail -1; sudo du -sh /var/lib/labkit/registry /opt/labkit/images")
    for line in used.splitlines():
        log(f"      {line}")
    # 봉인이 SSH 호스트 키를 지우므로 그 뒤로는 SSH 가 안 된다 → 봉인 스크립트 끝에서 스스로 꺼진다
    log("[a5] 봉인 (설정·키·주소·로그 지우기) 후 전원 끔")
    controller._sh(cfg, p["ip"], "sudo bash -s", timeout=600,
                   data=(SEAL + "systemd-run --on-active=3 /usr/bin/systemctl poweroff\n").encode())
    _wait_off(esx, p["vm"])
    log(f"      {p['vm']} 꺼짐 — 다음: labkit appliance export {name}")
    return {"ok": True, "vm": p["vm"]}


def _wait_off(esx, vm, timeout=300):
    t = time.time()
    while time.time() - t < timeout:
        st = {v["vm"]: v["power"] for v in esx.vms()}.get(vm)
        if st == "poweredOff":
            return
        time.sleep(5)
    raise RuntimeError(f"{vm} 이 꺼지지 않음")


# 켤 때 · 일시 중지에서 돌아올 때 · 스냅숏 되돌릴 때 호스트 시계로 한 번 맞춤 (VMware Tools).
# 시계가 앞서 있으면 Prometheus 가 새 표본을 버려 대시보드가 비고 TLS · 서명 확인도 어긋난다 (12/27 겪음)
TIMESYNC = ("time.synchronize.tools.startup", "time.synchronize.resume.disk", "time.synchronize.restore", "time.synchronize.continue")


def _timesync(text):
    add = "".join(f'\n      <vmw:ExtraConfig ovf:required="false" vmw:key="{k}" vmw:value="TRUE"/>'
                  for k in TIMESYNC if f'vmw:key="{k}"' not in text)
    return re.sub(r"(\n[ \t]*</VirtualHardwareSection>)", lambda m: add + m.group(1), text, count=1) if add else text


def _fix_ovf(text, version, vm=None):
    """govc 가 내보낸 OVF 를 배포용으로: 이름·MAC·guestinfo·주석 정리, 제품 정보 추가"""
    text = re.sub(r"\s*<rasd:Address>[0-9a-fA-F:]{17}</rasd:Address>", "", text)          # 고정 MAC
    text = re.sub(r"\s*<vmw:ExtraConfig[^>]*guestinfo\.[^>]*/>", "", text)                # 첫 부팅 값
    text = re.sub(r"\s*<vmw:Config[^>]*vmw:key=\"[^\"]*\.address\"[^>]*/>", "", text)
    text = re.sub(r"\s*<vmw:Config[^>]*vmw:key=\"[^\"]*addressType\"[^>]*/>", "", text)
    text = re.sub(r"\s*<vmw:ExtraConfig[^>]*vmw:key=\"nvram\"[^>]*/>", "", text)                  # 빌드 VM 이름
    text = re.sub(r"\s*<AnnotationSection[^>]*>.*?</AnnotationSection>", "", text, flags=re.S)
    text = re.sub(r"(<VirtualSystem ovf:id=\")[^\"]+", r"\1labkit-controller", text)
    text = re.sub(r"(<vssd:VirtualSystemIdentifier>)[^<]+", r"\1labkit-controller", text)
    text = re.sub(r"(<VirtualSystem[^>]*>\s*<Info>[^<]*</Info>\s*<Name>)[^<]+", r"\1labkit-controller", text)
    product = (f"\n    <AnnotationSection>\n      <Info>A human-readable annotation</Info>\n"
               f"      <Annotation>{PRODUCT} {version} - open the VM console for the address and setup code, "
               f"then browse to it.</Annotation>\n    </AnnotationSection>\n"
               f"    <ProductSection>\n      <Info>Information about the installed software</Info>\n"
               f"      <Product>{PRODUCT}</Product>\n      <Vendor>labkit</Vendor>\n"
               f"      <Version>{version}</Version>\n      <FullVersion>{version}</FullVersion>\n"
               f"    </ProductSection>")
    text = re.sub(r"(<VirtualSystem[^>]*>\s*<Info>[^<]*</Info>\s*<Name>[^<]*</Name>)", r"\1" + product, text, count=1)
    text = _timesync(text)
    if re.search(r"guestinfo\.|00:50:56:3a|labkit:\{|labkit:\{&quot;|lk-[a-z0-9-]+\.nvram", text):
        raise RuntimeError("OVF 에 노드 흔적(guestinfo·MAC·주석)이 남음")
    if vm and vm in text:
        raise RuntimeError(f"OVF 에 빌드 VM 이름({vm})이 남음")
    return text


def export(cfg, name, out_dir, version=None, reuse=False, log=print):
    version = version or __version__
    esx = Esxi(cfg)
    vm = nodes.vm_name(name)
    v = esx._own(vm)                              # labkit 이 만든 VM 만
    if (v["labkit"] or {}).get("role") != "controller":
        raise EsxiError(f"{vm} 은 어플라이언스 빌드 VM 이 아님")
    if v["power"] != "poweredOff":
        raise EsxiError(f"{vm} 이 켜져 있음 — build 가 끝난 뒤 export")
    out = Path(out_dir).resolve()
    work = out / f".export-{vm}"
    src = work / vm
    if reuse and list(src.glob("*.ovf")):
        log(f"[e1] 받아 둔 내보내기 재사용 ({src})")
    else:
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        log(f"[e1] {vm} 내보내기 (ESXi → {work})")
        esx.run("vm.change", "-vm", vm, "-e", "guestinfo.metadata=", "-e", "guestinfo.metadata.encoding=",
                "-e", "guestinfo.userdata=", "-e", "guestinfo.userdata.encoding=")
        t = time.time()
        esx.run("export.ovf", "-vm", vm, str(work))
        log(f"      {time.time() - t:.0f} 초")
    ovf = next(src.glob("*.ovf"))
    text = ovf.read_text()
    hrefs = re.findall(r'ovf:href="([^"]+\.vmdk)"', text)
    disks = sorted(src.glob("*.vmdk"))
    if len(hrefs) != len(disks):
        raise RuntimeError(f"OVF 디스크 {len(hrefs)}개 / 파일 {len(disks)}개가 다름")
    log(f"      디스크 {', '.join(f'{d.name} {d.stat().st_size / 2**30:.2f} GiB' for d in disks)}")
    log("[e2] OVF 정리 (guestinfo·주석·이름 → 제품 정보)")
    base = f"labkit-controller-{version}"
    plan = []
    for i, h in enumerate(hrefs, 1):
        cur = src / h if (src / h).exists() else disks[i - 1]
        new = f"{base}-disk{i}.vmdk"
        text = text.replace(f'ovf:href="{h}"', f'ovf:href="{new}"')
        plan.append((cur, src / new))
    text = _fix_ovf(text, version, vm)            # 흔적이 남으면 여기서 멈춤 (파일은 아직 그대로)
    for cur, new in plan:
        if cur != new:
            cur.rename(new)
    new_ovf = src / f"{base}.ovf"
    new_ovf.write_text(text)
    if ovf != new_ovf:
        ovf.unlink()
    for m in src.glob("*.mf"):
        m.unlink()
    files = [new_ovf] + [n for _, n in plan]
    mf = src / f"{base}.mf"
    mf.write_text("".join(f"SHA256({f.name})= {_sha256(f)}\n" for f in files))
    log("[e3] OVA 묶기 (ovf → mf → 디스크 순서)")
    ova = out / f"{base}.ova"
    with tarfile.open(ova, "w", format=tarfile.USTAR_FORMAT) as tar:
        for f in [new_ovf, mf] + [n for _, n in plan]:
            ti = tar.gettarinfo(str(f), arcname=f.name)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            with open(f, "rb") as fh:
                tar.addfile(ti, fh)
    digest = _sha256(ova)
    Path(f"{ova}.sha256").write_text(f"{digest}  {ova.name}\n")
    shutil.rmtree(work, ignore_errors=True)       # (--reuse 는 실패했을 때만 쓸모 있음)
    log(f"      {ova} ({ova.stat().st_size / 2**30:.2f} GiB)\n      sha256 {digest}")
    return {"ok": True, "ova": str(ova), "sha256": digest}


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
