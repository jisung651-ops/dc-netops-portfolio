#!/usr/bin/env python3
"""ESXi 없이 컨트롤러 OVA 굽기 — VirtualBox 안 리눅스 빌드 VM 에서 돈다.

ESXi 경로(labkit appliance build/export)와 같은 단계를 같은 함수로 밟는다. 하이퍼바이저만 다르다.

  seed    <골든.vmdk> <결과.vdi> <ip>          골든 이미지 복사본에 임시 NoCloud 시드(첫 부팅 값)를 넣어 VDI 로
  install <ip> <노드이미지.vmdk>...             컨트롤러 소프트웨어 · 앱 이미지 · 노드 이미지 · 봉인 · 전원 끔
  verify  <디스크.vdi>                          종료 중 쌓인 로그를 비우고 봉인 결과 확인 (임시 시드·키·주소·로그)
  export  <디스크.vdi> <출력 폴더> [버전]        streamOptimized vmdk + VMware OVF(vmx-20·EFI·pvscsi·vmxnet3) → OVA

환경 변수
  LK_SRC             OVA 에 넣을 labkit 소스 트리 (기본 /work/src/lab9_labkit) — 이 트리의 버전이 OVA 버전
  LK_CFG             빌드용 labkit.yml (기본 /work/vbox/labkit.yml: 빌드 VM 망·빌드 전용 키, 개인 정보 없음)
  LABKIT_RELEASE_KEY 업그레이드 서명 키 경로. 옆의 .pub 만 있으면 된다 (개인 키는 빌드 VM 에 두지 않음)

VirtualBox 쪽(VM 만들기·켜기·끄기·디스크 옮기기)은 호스트에서 VBoxManage 로 한다.
"""
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

SRC = Path(os.environ.get("LK_SRC", "/work/src/lab9_labkit"))
sys.path.insert(0, str(SRC))

from labkit import __version__, appliance, catalog, cloudinit, config, controller, ipam, nodes  # noqa: E402

CFG = os.environ.get("LK_CFG", "/work/vbox/labkit.yml")
NAME = "appbuild"
BUILD_DS = "/etc/cloud/cloud.cfg.d/99-zz-lkbuild.cfg"      # 빌드 때만: 99-labkit.cfg(VMware) 뒤에 읽혀 NoCloud 로
SEED = "/var/lib/cloud/seed/nocloud"
MNT = "/mnt/lkvbox"
NBD = "/dev/nbd1"
MAP = "lkvbox-root"

# 골든 이미지와 같은 방식: 빌드 VM 의 ubuntu-vg 와 이름이 겹치므로 VG 를 켜지 않고 LV 를 dmsetup 으로 직접 매핑
ATTACH = r"""
set -euo pipefail
modprobe nbd max_part=8
# 앞 실행이 남긴 매핑·연결부터 정리 (남아 있으면 새 연결이 I/O 오류만 낸다)
mountpoint -q {mnt} && umount {mnt}
dmsetup info {map} >/dev/null 2>&1 && dmsetup remove --retry {map}
qemu-nbd -d {nbd} >/dev/null 2>&1 || true
sleep 1
qemu-nbd {ro} -c {nbd} "{img}"
# 바로 앞 분리가 덜 끝났으면 파티션이 늦게 뜬다 → 읽힐 때까지 기다림
for i in $(seq 30); do
  [ -b {nbd}p3 ] && dd if={nbd}p3 of=/dev/null bs=4k count=1 status=none 2>/dev/null && break
  sleep 1
done
META=$(dd if={nbd}p3 bs=1M count=1 status=none | strings)
EXT=$(echo "$META" | awk '/extent_size =/{{v=$3}} END{{print v}}')
PES=$(echo "$META" | awk '/pe_start =/{{v=$3}} END{{print v}}')
CNT=$(echo "$META" | awk '/extent_count =/{{v=$3}} END{{print v}}')
dmsetup create {map} {dmro} --table "0 $((CNT*EXT)) linear {nbd}p3 $PES"
mkdir -p {mnt}
mount {mro} /dev/mapper/{map} {mnt}
"""
DETACH = f"""
sync
mountpoint -q {MNT} && umount {MNT}
dmsetup info {MAP} >/dev/null 2>&1 && dmsetup remove --retry {MAP}
qemu-nbd -d {NBD} >/dev/null 2>&1 || true
sleep 2
"""

# 봉인 앞에 붙인다: 빌드 때 넣은 임시 시드를 지워 데이터소스를 골든 이미지 그대로(VMware guestinfo)로
SEAL_PRE = f"rm -f {BUILD_DS}\nrm -rf /var/lib/cloud/seed\n"


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sh(script):
    subprocess.run(["sudo", "bash", "-c", script], check=True)


def attach(img, ro=False):
    sh(ATTACH.format(nbd=NBD, img=img, map=MAP, mnt=MNT, ro="-r" if ro else "",
                     dmro="--readonly" if ro else "", mro="-o ro" if ro else ""))


def detach():
    subprocess.run(["sudo", "bash", "-c", DETACH], check=False)


def put(path, text, mode="0644"):
    p = subprocess.run(["sudo", "install", "-D", "-m", mode, "/dev/stdin", f"{MNT}{path}"],
                       input=text.encode(), check=True)
    return p


def seed(golden, out, ip):
    cfg = config.load(CFG)
    role = catalog.role(cfg, "controller")
    mac = ipam.mac_for(ip)
    meta = cloudinit.metadata(cfg, NAME, ip, mac)
    net = meta.pop("network")
    user = cloudinit.userdata(cfg, NAME, ip, role)
    out = Path(out).resolve()
    ovl = out.with_suffix(".seed.qcow2")
    log(f"[s1] 골든 이미지 덮개 ({Path(golden).name})")
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "vmdk", "-b", str(Path(golden).resolve()),
                    str(ovl)], check=True)
    try:
        attach(ovl)
        log(f"[s2] 임시 시드: NoCloud · {NAME} {ip} · MAC {mac}")
        put(BUILD_DS, "# labkit VirtualBox 빌드 때만 (봉인이 지움)\ndatasource_list: [ NoCloud, None ]\n")
        put(f"{SEED}/meta-data", json.dumps(meta) + "\n")
        put(f"{SEED}/user-data", user, "0600")
        put(f"{SEED}/network-config", json.dumps(net) + "\n")
    finally:
        detach()
    log(f"[s3] VDI 로 ({out.name})")
    out.unlink(missing_ok=True)
    subprocess.run(["qemu-img", "convert", "-O", "vdi", str(ovl), str(out)], check=True)
    ovl.unlink()
    print(json.dumps({"vdi": str(out), "ip": ip, "mac": mac, "vbox_mac": mac.replace(":", "").upper()}))


def install(ip, images):
    cfg = config.load(CFG)
    from labkit import system
    pub = Path(str(system.release_key()) + ".pub")
    if not pub.is_file():                         # 키 없이 구우면 그 OVA 는 포털 업그레이드를 못 받음 → 시작 전에 멈춤
        raise SystemExit(f"서명 공개 키 없음: {pub} (LABKIT_RELEASE_KEY 를 주고 다시)")
    for img in images:
        if not Path(img).is_file():
            raise SystemExit(f"노드 이미지 파일 없음: {img}")
    log(f"[a1] 빌드용 노드 {ip} 첫 부팅 대기")
    r = nodes.ready(cfg, ip, catalog.role(cfg, "controller").get("check"), timeout=600)
    if not r.get("ok"):
        raise SystemExit(f"빌드용 노드 준비 실패: {r}")
    log(f"      {r['ready']}")
    log("[a2] 컨트롤러 소프트웨어 (labkit " + __version__ + ")")
    controller.prepare(cfg, ip, log=print)
    log("[a3] 앱 이미지 → 내장 저장소")
    controller.sync_apps(cfg, ip, None, log=print)
    for img in images:
        log(f"[a4] 노드 이미지 {Path(img).name} 넣기")
        appliance._push_file(cfg, ip, img, f"/opt/labkit/images/{Path(img).name}")
    for line in controller._sh(cfg, ip, "df -h / | tail -1; sudo du -sh /var/lib/labkit/registry /opt/labkit/images; "
                                        "cat /etc/labkit/release-keys 2>/dev/null | cut -c1-60").splitlines():
        print(f"      {line}")
    log("[a5] 봉인 (임시 시드·설정·키·주소·로그 지우기) 후 전원 끔")
    seal = appliance.SEAL.replace("set -e\n", "set -e\n" + SEAL_PRE, 1)
    controller._sh(cfg, ip, "sudo bash -s", timeout=600,
                   data=(seal + "systemd-run --on-active=3 /usr/bin/systemctl poweroff\n").encode())
    log("      봉인 끝 — 호스트에서 VM 이 꺼지면 디스크를 빌드 VM 으로 옮겨 verify · export")


CHECKS = [
    # (설명, 셸 조건: 참이어야 통과)
    ("임시 시드 설정 지움", f"[ ! -e {MNT}{BUILD_DS} ]"),
    ("임시 시드 폴더 지움", f"[ ! -e {MNT}/var/lib/cloud/seed ]"),
    ("데이터소스 = VMware guestinfo", f"grep -q 'datasource_list: \\[ VMware, None \\]' {MNT}/etc/cloud/cloud.cfg.d/99-labkit.cfg"),
    ("cloud-init 상태 비움", f"[ -z \"$(ls -A {MNT}/var/lib/cloud 2>/dev/null)\" ]"),
    ("machine-id 비움 (uninitialized = 첫 부팅에 새로)", f"grep -qx uninitialized {MNT}/etc/machine-id || [ ! -s {MNT}/etc/machine-id ]"),
    ("SSH 호스트 키 없음", f"! ls {MNT}/etc/ssh/ssh_host_* >/dev/null 2>&1"),
    ("authorized_keys 없음", f"! ls {MNT}/home/*/.ssh/authorized_keys {MNT}/root/.ssh/authorized_keys >/dev/null 2>&1"),
    ("labkit 설정·비밀 없음", f"[ ! -e {MNT}/etc/labkit/labkit.yml ] && [ ! -e {MNT}/etc/labkit/secret.env ]"),
    ("포털 인증서 없음", f"[ ! -e {MNT}/etc/labkit/tls ]"),
    ("node.json 없음", f"[ ! -e {MNT}/etc/labkit/node.json ]"),
    ("netplan = DHCP 선택 하나", f"[ \"$(ls {MNT}/etc/netplan)\" = 50-labkit-appliance.yaml ]"),
    ("호스트 이름 labkit-controller", f"[ \"$(cat {MNT}/etc/hostname)\" = labkit-controller ]"),
    ("빌드 이름(appbuild) 흔적 없음", f"! grep -rqs appbuild {MNT}/etc/hosts {MNT}/etc/hostname {MNT}/etc/netplan {MNT}/etc/cloud"),
    ("업그레이드 서명 키 있음", f"grep -q labkit-release {MNT}/etc/labkit/release-keys"),
    ("엔진 버전", f"grep -q '__version__ = \"{__version__}\"' {MNT}/opt/labkit/lib/labkit/__init__.py"),
    ("노드 이미지 있음", f"ls {MNT}/opt/labkit/images/*.vmdk >/dev/null"),
    ("내장 저장소 자료 있음", f"[ -d {MNT}/var/lib/labkit/registry/docker/registry/v2/repositories ]"),
    ("ubuntu 암호 잠김", f"grep -q '^ubuntu:!' {MNT}/etc/shadow"),
    ("로그 비움", f"[ -z \"$(find {MNT}/var/log -type f -size +0 | head -1)\" ]"),
]


def scrub(vdi):
    """봉인 뒤 전원을 끄는 몇 초 동안 쌓인 로그(빌드 이름이 찍힘)를 비우고 빈 공간을 0 으로 채운다"""
    attach(vdi)
    try:
        sh(f"find {MNT}/var/log/journal -type f -name '*.journal*' -print0 | xargs -0 -r rm -f; "
           f"find {MNT}/var/log -type f -size +0 -print0 | xargs -0 -r truncate -s 0; "
           f"rm -f {MNT}/var/lib/systemd/random-seed")
        # VirtualBox SATA 는 봉인의 fstrim 을 디스크까지 내려보내지 않는다 → 빈 블록을 0 으로 (OVA 크기 줄이기)
        sh(f"umount {MNT} && zerofree /dev/mapper/{MAP}")
    finally:
        detach()
    log("종료 중 쌓인 로그 비움 · 빈 공간 0 으로")


def verify(vdi):
    attach(vdi, ro=True)
    bad = 0
    try:
        for name, cond in CHECKS:
            ok = subprocess.run(["sudo", "bash", "-c", cond]).returncode == 0
            bad += not ok
            print(f"  {'OK ' if ok else '실패'} {name}")
        reg = subprocess.run(["sudo", "bash", "-c", f"ls {MNT}/var/lib/labkit/registry/docker/registry/v2/repositories/* -d"],
                             capture_output=True, text=True).stdout.split()
        print(f"  저장소: {', '.join(sorted(Path(r).name for r in reg))}")
    finally:
        detach()
    if bad:
        raise SystemExit(f"봉인 확인 실패 {bad}개")
    log("봉인 확인 통과")


OVF = """<?xml version="1.0" encoding="UTF-8"?>
<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:cim="http://schemas.dmtf.org/wbem/wscim/1/common" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" xmlns:rasd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_ResourceAllocationSettingData" xmlns:vmw="http://www.vmware.com/schema/ovf" xmlns:vssd="http://schemas.dmtf.org/wbem/wscim/1/cim-schema/2/CIM_VirtualSystemSettingData" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <References>
    <File ovf:href="{disk}" ovf:id="file1" ovf:size="{size}"/>
  </References>
  <DiskSection>
    <Info>Virtual disk information</Info>
    <Disk ovf:capacity="{capacity}" ovf:capacityAllocationUnits="byte" ovf:diskId="vmdisk1" ovf:fileRef="file1" ovf:format="http://www.vmware.com/interfaces/specifications/vmdk.html#streamOptimized" ovf:populatedSize="{populated}"/>
  </DiskSection>
  <NetworkSection>
    <Info>The list of logical networks</Info>
    <Network ovf:name="VM Network">
      <Description>The VM Network network</Description>
    </Network>
  </NetworkSection>
  <VirtualSystem ovf:id="labkit-controller">
    <Info>A virtual machine</Info>
    <Name>labkit-controller</Name>
    <AnnotationSection>
      <Info>A human-readable annotation</Info>
      <Annotation>{product} {version} - open the VM console for the address and setup code, then browse to it.</Annotation>
    </AnnotationSection>
    <ProductSection>
      <Info>Information about the installed software</Info>
      <Product>{product}</Product>
      <Vendor>labkit</Vendor>
      <Version>{version}</Version>
      <FullVersion>{version}</FullVersion>
    </ProductSection>
    <OperatingSystemSection ovf:id="94" vmw:osType="ubuntu64Guest">
      <Info>The kind of installed guest operating system</Info>
      <Description>Ubuntu Linux (64-bit)</Description>
    </OperatingSystemSection>
    <VirtualHardwareSection>
      <Info>Virtual hardware requirements</Info>
      <System>
        <vssd:ElementName>Virtual Hardware Family</vssd:ElementName>
        <vssd:InstanceID>0</vssd:InstanceID>
        <vssd:VirtualSystemIdentifier>labkit-controller</vssd:VirtualSystemIdentifier>
        <vssd:VirtualSystemType>vmx-20</vssd:VirtualSystemType>
      </System>
      <Item>
        <rasd:AllocationUnits>hertz * 10^6</rasd:AllocationUnits>
        <rasd:Description>Number of Virtual CPUs</rasd:Description>
        <rasd:ElementName>{cpu} virtual CPU(s)</rasd:ElementName>
        <rasd:InstanceID>1</rasd:InstanceID>
        <rasd:ResourceType>3</rasd:ResourceType>
        <rasd:VirtualQuantity>{cpu}</rasd:VirtualQuantity>
        <vmw:CoresPerSocket ovf:required="false">1</vmw:CoresPerSocket>
      </Item>
      <Item>
        <rasd:AllocationUnits>byte * 2^20</rasd:AllocationUnits>
        <rasd:Description>Memory Size</rasd:Description>
        <rasd:ElementName>{mem}MB of memory</rasd:ElementName>
        <rasd:InstanceID>2</rasd:InstanceID>
        <rasd:ResourceType>4</rasd:ResourceType>
        <rasd:VirtualQuantity>{mem}</rasd:VirtualQuantity>
      </Item>
      <Item>
        <rasd:Address>0</rasd:Address>
        <rasd:Description>SCSI Controller</rasd:Description>
        <rasd:ElementName>SCSI Controller 0</rasd:ElementName>
        <rasd:InstanceID>3</rasd:InstanceID>
        <rasd:ResourceSubType>VirtualSCSI</rasd:ResourceSubType>
        <rasd:ResourceType>6</rasd:ResourceType>
      </Item>
      <Item ovf:required="false">
        <rasd:AutomaticAllocation>false</rasd:AutomaticAllocation>
        <rasd:ElementName>VirtualVideoCard</rasd:ElementName>
        <rasd:InstanceID>4</rasd:InstanceID>
        <rasd:ResourceType>24</rasd:ResourceType>
        <vmw:Config ovf:required="false" vmw:key="useAutoDetect" vmw:value="false"/>
        <vmw:Config ovf:required="false" vmw:key="videoRamSizeInKB" vmw:value="16384"/>
      </Item>
      <Item>
        <rasd:AddressOnParent>0</rasd:AddressOnParent>
        <rasd:ElementName>Hard Disk 1</rasd:ElementName>
        <rasd:HostResource>ovf:/disk/vmdisk1</rasd:HostResource>
        <rasd:InstanceID>5</rasd:InstanceID>
        <rasd:Parent>3</rasd:Parent>
        <rasd:ResourceType>17</rasd:ResourceType>
      </Item>
      <Item>
        <rasd:AddressOnParent>7</rasd:AddressOnParent>
        <rasd:AutomaticAllocation>true</rasd:AutomaticAllocation>
        <rasd:Connection>VM Network</rasd:Connection>
        <rasd:Description>VmxNet3 ethernet adapter on &quot;VM Network&quot;</rasd:Description>
        <rasd:ElementName>Ethernet 1</rasd:ElementName>
        <rasd:InstanceID>6</rasd:InstanceID>
        <rasd:ResourceSubType>VmxNet3</rasd:ResourceSubType>
        <rasd:ResourceType>10</rasd:ResourceType>
        <vmw:Config ovf:required="false" vmw:key="wakeOnLanEnabled" vmw:value="false"/>
      </Item>
      <vmw:Config ovf:required="false" vmw:key="firmware" vmw:value="efi"/>
      <vmw:Config ovf:required="false" vmw:key="tools.syncTimeWithHost" vmw:value="true"/>
      <vmw:ExtraConfig ovf:required="false" vmw:key="time.synchronize.tools.startup" vmw:value="TRUE"/>
      <vmw:ExtraConfig ovf:required="false" vmw:key="time.synchronize.resume.disk" vmw:value="TRUE"/>
      <vmw:ExtraConfig ovf:required="false" vmw:key="time.synchronize.restore" vmw:value="TRUE"/>
      <vmw:ExtraConfig ovf:required="false" vmw:key="time.synchronize.continue" vmw:value="TRUE"/>
      <vmw:Config ovf:required="false" vmw:key="tools.toolsUpgradePolicy" vmw:value="manual"/>
      <vmw:Config ovf:required="false" vmw:key="powerOpInfo.powerOffType" vmw:value="soft"/>
      <vmw:Config ovf:required="false" vmw:key="powerOpInfo.resetType" vmw:value="soft"/>
    </VirtualHardwareSection>
  </VirtualSystem>
</Envelope>
"""


def trim_stream_tail(path, capacity):
    """qemu 의 streamOptimized vmdk 는 마지막 그레인 뒤를 0 섹터 여러 개로 채운다. VMware(ovftool 의 VMX 변환 ·
    Workstation 가져오기)는 첫 0 섹터를 끝 표시(EOS)로 보고 읽기를 멈춘 뒤 거기까지로 SHA 를 내므로 매니페스트와
    어긋난다. 마지막 그레인을 찾아 그 뒤에 EOS 섹터 하나만 남기고 자른다. 잘라 낸 바이트 수를 돌려준다."""
    size = path.stat().st_size
    with open(path, "r+b") as f:
        pos, last = size, -1
        while pos > 0 and last < 0:                    # 마지막 0 아닌 바이트
            n = min(1 << 20, pos)
            pos -= n
            f.seek(pos)
            chunk = f.read(n).rstrip(b"\0")
            if chunk:
                last = pos + len(chunk) - 1
        if last < 0:
            raise SystemExit("vmdk 가 비어 있음")
        sec = last // 512
        for s in range(sec, max(sec - 160, 0), -1):     # 압축 그레인 표시: LBA(8) · 길이(4) · 데이터
            f.seek(s * 512)
            head = f.read(12)
            lba, length = int.from_bytes(head[:8], "little"), int.from_bytes(head[8:12], "little")
            end = s * 512 + 12 + length
            if lba % 128 == 0 and lba * 512 < capacity and 0 < length <= 65536 + 1024 and end > last:
                new = -(-end // 512) * 512 + 512
                if new < size:
                    f.truncate(new)
                return size - new
    raise SystemExit("vmdk 끝에서 마지막 그레인을 못 찾음 (qemu 출력 형식이 바뀌었나?)")


def export(vdi, out_dir, version=None):
    version = version or __version__
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = out / ".export-vbox"
    subprocess.run(["rm", "-rf", str(work)], check=True)
    work.mkdir()
    base = f"labkit-controller-{version}"
    disk = work / f"{base}-disk1.vmdk"
    log(f"[e1] streamOptimized vmdk ({Path(vdi).name} → {disk.name})")
    subprocess.run(["qemu-img", "convert", "-O", "vmdk", "-o", "subformat=streamOptimized,adapter_type=lsilogic",
                    str(vdi), str(disk)], check=True)
    info = json.loads(subprocess.run(["qemu-img", "info", "--output=json", str(vdi)],
                                     capture_output=True, text=True, check=True).stdout)
    capacity = info["virtual-size"]
    populated = info.get("actual-size", 0)
    cut = trim_stream_tail(disk, capacity)
    log(f"      {disk.stat().st_size / 2**30:.2f} GiB (가상 {capacity / 2**30:.0f} GiB) · 끝 0 섹터 {cut // 512}개 자름")
    log("[e2] VMware OVF (vmx-20 · EFI · pvscsi · vmxnet3) — 제품 정보 포함")
    size = appliance.APPLIANCE_SIZE
    text = OVF.format(disk=disk.name, size=disk.stat().st_size, capacity=capacity, populated=populated,
                      product=appliance.PRODUCT, version=version, cpu=size["cpu"], mem=size["mem"])
    if "guestinfo." in text or "00:50:56:3a" in text or NAME in text:
        raise SystemExit("OVF 에 빌드 흔적이 남음")
    ovf = work / f"{base}.ovf"
    ovf.write_text(text)
    mf = work / f"{base}.mf"
    mf.write_text("".join(f"SHA256({f.name})= {appliance._sha256(f)}\n" for f in (ovf, disk)))
    log("[e3] OVA 묶기 (ovf → mf → 디스크 순서)")
    ova = out / f"{base}.ova"
    with tarfile.open(ova, "w", format=tarfile.USTAR_FORMAT) as tar:
        for f in (ovf, mf, disk):
            ti = tar.gettarinfo(str(f), arcname=f.name)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            with open(f, "rb") as fh:
                tar.addfile(ti, fh)
    digest = appliance._sha256(ova)
    Path(f"{ova}.sha256").write_text(f"{digest}  {ova.name}\n")
    subprocess.run(["rm", "-rf", str(work)], check=True)
    log(f"      {ova} ({ova.stat().st_size / 2**30:.2f} GiB)\n      sha256 {digest}")


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "seed" and len(args) == 3:
        seed(*args)
    elif cmd == "install" and len(args) >= 2:
        install(args[0], args[1:])
    elif cmd == "verify" and len(args) == 1:
        scrub(args[0])
        verify(args[0])
    elif cmd == "export" and len(args) in (2, 3):
        export(*args)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
