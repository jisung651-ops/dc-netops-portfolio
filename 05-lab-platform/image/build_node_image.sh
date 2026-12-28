#!/bin/bash
# labkit 노드 이미지 빌더
#
# Ubuntu Server 24.04 OVA 의 디스크(vmdk)를 받아, 인터넷 되는 리눅스(빌드 호스트)에서
# chroot 로 업데이트·패키지를 구워 넣고, 첫 부팅을 VMware guestinfo(cloud-init) 로 받게 봉인한다.
# 결과는 ESXi 로 바로 가져갈 수 있는 streamOptimized vmdk.
#
#   sudo ./build_node_image.sh [--release] <원본.vmdk> <결과.vmdk> [관리자_공개키_파일]
#
#   --release  배포용: 공개 키를 굽지 않고 ubuntu 암호를 잠근다 (접속은 노드마다 guestinfo 로 넣는 키로만).
#              빌드 흔적(히스토리·known_hosts·로그)도 지운다. 끝나면 scan_release.sh 로 한 번 더 확인할 것.
#
# 원본 vmdk 는 읽기만 한다 (변경은 qcow2 덮개에). 빌드 호스트에 같은 이름의 LVM VG(ubuntu-vg)가
# 있어도 되도록, VG 를 활성화하지 않고 LV 를 dmsetup 으로 직접 매핑한다.
set -euo pipefail

RELEASE=0
[ "${1:-}" = "--release" ] && { RELEASE=1; shift; }
SRC=${1:?원본 vmdk}
OUT=${2:?결과 vmdk}
PUBKEY=${3:-}
WORK=$(dirname "$(readlink -f "$OUT")")
OVL=$WORK/.build-overlay.qcow2
NBD=/dev/nbd0
MAP=labkit-build-root
MNT=/mnt/labkit-build
PKGS="docker.io docker-compose-v2 chrony jq tcpdump iperf3 snmp mtr-tiny net-tools traceroute \
      python3-pip python3-venv python3-yaml git curl htop tmux"
IMG_NAME=$(basename "$OUT" .vmdk)

log(){ printf '\n[%s] %s\n' "$(date +%T)" "$*"; }

cleanup(){
  set +e
  for m in dev/pts dev proc sys run boot/efi boot ""; do mountpoint -q "$MNT/$m" && umount -l "$MNT/$m"; done
  dmsetup info "$MAP" >/dev/null 2>&1 && dmsetup remove "$MAP"
  qemu-nbd -d "$NBD" >/dev/null 2>&1
}
trap cleanup EXIT

log "준비: nbd, 덮개"
modprobe nbd max_part=8
cleanup; set -e
rm -f "$OVL"
qemu-img create -q -f qcow2 -F vmdk -b "$(readlink -f "$SRC")" "$OVL"
qemu-nbd --discard=unmap -c "$NBD" "$OVL"
sleep 2

log "LV 직접 매핑 (VG 활성화 안 함)"
# PV 첫 1MiB 의 LVM 텍스트 메타데이터에서 마지막 판의 pe_start·LV 첫 구간을 읽는다
META=$(dd if=${NBD}p3 bs=1M count=1 status=none | strings)
EXT=$(echo "$META" | awk '/extent_size =/{v=$3} END{print v}')
PES=$(echo "$META" | awk '/pe_start =/{v=$3} END{print v}')
CNT=$(echo "$META" | awk '/extent_count =/{v=$3} END{print v}')
SEGS=$(echo "$META" | awk '/segment_count =/{v=$3} END{print v}')
[ "$SEGS" = 1 ] || { echo "LV 구간이 $SEGS 개 — 지원 안 함"; exit 1; }
dmsetup create "$MAP" --table "0 $((CNT*EXT)) linear ${NBD}p3 $PES"
mkdir -p "$MNT"
mount /dev/mapper/$MAP "$MNT"
mount ${NBD}p2 "$MNT/boot"
mount ${NBD}p1 "$MNT/boot/efi"
for m in dev dev/pts proc sys run; do mount --bind /$m "$MNT/$m"; done

log "chroot: 업데이트 + 패키지 (서비스는 띄우지 않음)"
printf '#!/bin/sh\nexit 101\n' > "$MNT/usr/sbin/policy-rc.d"; chmod +x "$MNT/usr/sbin/policy-rc.d"
mv "$MNT/etc/resolv.conf" "$MNT/etc/resolv.conf.labkit" 2>/dev/null || true
cp /etc/resolv.conf "$MNT/etc/resolv.conf" 2>/dev/null || echo "nameserver 1.1.1.1" > "$MNT/etc/resolv.conf"
grep -q '^nameserver' "$MNT/etc/resolv.conf" && grep -q '127.0.0.53' "$MNT/etc/resolv.conf" && echo "nameserver 1.1.1.1" > "$MNT/etc/resolv.conf"
install -m 755 "$(dirname "$(readlink -f "$0")")/provision.sh" "$MNT/tmp/labkit-provision.sh"
chroot "$MNT" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root \
  LK_PKGS="$PKGS" LK_USER=ubuntu bash /tmp/labkit-provision.sh
rm -f "$MNT/tmp/labkit-provision.sh"
rm -f "$MNT/usr/sbin/policy-rc.d"
rm -f "$MNT/etc/resolv.conf"; mv "$MNT/etc/resolv.conf.labkit" "$MNT/etc/resolv.conf" 2>/dev/null || ln -sf ../run/systemd/resolve/stub-resolv.conf "$MNT/etc/resolv.conf"

# chroot 안 update-grub 은 root 를 빌드용 매핑(/dev/mapper/$MAP)으로 적는다 → 실제 LV 이름으로
ROOTDEV=/dev/mapper/ubuntu--vg-ubuntu--lv
sed -i "s#/dev/mapper/$MAP#$ROOTDEV#g" "$MNT/boot/grub/grub.cfg"
if grep -q "$MAP" "$MNT/boot/grub/grub.cfg"; then echo "grub.cfg 에 빌드 경로가 남음"; exit 1; fi

log "첫 부팅 설정: cloud-init 을 VMware guestinfo 로"
rm -f "$MNT/etc/cloud/cloud-init.disabled" \
      "$MNT/etc/cloud/cloud.cfg.d/99-installer.cfg" \
      "$MNT/etc/cloud/cloud.cfg.d/90-installer-network.cfg"
# 패키지 기본값 90_dpkg.cfg(데이터소스 30여 개)보다 뒤에 읽히도록 99. 앞이면 GCE 를 먼저 찾느라 DHCP 30초를 기다린다
rm -f "$MNT/etc/cloud/cloud.cfg.d/90-labkit.cfg"
cat > "$MNT/etc/cloud/cloud.cfg.d/99-labkit.cfg" <<'EOF'
# labkit: 첫 부팅 설정은 VMX guestinfo.metadata / guestinfo.userdata 로 받는다
datasource_list: [ VMware, None ]
datasource:
  VMware:
    allow_raw_data: true
# 디스크를 키워 만든 노드는 첫 부팅에 파티션·PV·LV·파일시스템까지 늘린다 (runcmd 에서 LV)
growpart:
  mode: auto
  devices: ['/dev/sda3']
resize_rootfs: true
EOF
cat > "$MNT/etc/docker/daemon.json" <<'EOF'
{ "log-driver": "json-file", "log-opts": { "max-size": "10m", "max-file": "3" } }
EOF
mkdir -p "$MNT/etc/labkit"
cat > "$MNT/usr/local/sbin/labkit-grow" <<'EOF'
#!/bin/sh
# 디스크를 키운 노드: 파티션 → PV → LV → ext4 (여러 번 돌려도 됨)
set -e
growpart /dev/sda 3 2>/dev/null || true
pvresize /dev/sda3 >/dev/null
lvextend -q -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv >/dev/null 2>&1 || true
EOF
chmod 755 "$MNT/usr/local/sbin/labkit-grow"

log "봉인: 네트워크·machine-id·호스트 키·로그"
rm -f "$MNT"/etc/netplan/*.yaml
rm -rf "$MNT"/var/lib/cloud/* "$MNT"/var/log/cloud-init*.log
: > "$MNT/etc/machine-id"; rm -f "$MNT/var/lib/dbus/machine-id"
rm -f "$MNT"/etc/ssh/ssh_host_*
find "$MNT/var/log" -type f -name '*.log' -size +0 -print0 | xargs -0 -r truncate -s 0
rm -f "$MNT/root/.bash_history" "$MNT/home/ubuntu/.bash_history"
rm -f "$MNT/root/.ssh/known_hosts" "$MNT/home/ubuntu/.ssh/known_hosts" "$MNT/home/ubuntu/.ssh/authorized_keys"
rm -rf "$MNT/root/.cache" "$MNT/home/ubuntu/.cache" "$MNT"/tmp/* "$MNT"/var/tmp/*
find "$MNT/var/log/journal" -type f -name '*.journal' -print0 2>/dev/null | xargs -0 -r rm -f
if [ "$RELEASE" = 1 ]; then
  [ -n "$PUBKEY" ] && echo "--release 에서는 공개 키를 굽지 않음 (무시)"
  # 원본 OVA 설치기 로그와 빌드 중 로그를 모두 비운다
  rm -rf "$MNT/var/log/installer" "$MNT/var/crash"/* "$MNT/var/lib/apt/lists"/*
  find "$MNT/var/log" -type f \( -name '*.gz' -o -name '*.[0-9]' -o -name '*.old' \) -print0 | xargs -0 -r rm -f
  find "$MNT/var/log" -type f -print0 | xargs -0 -r truncate -s 0
  chroot "$MNT" passwd -l ubuntu >/dev/null
elif [ -n "$PUBKEY" ]; then
  install -d -m 700 -o 1000 -g 1000 "$MNT/home/ubuntu/.ssh"
  install -m 600 -o 1000 -g 1000 "$PUBKEY" "$MNT/home/ubuntu/.ssh/authorized_keys"
fi
cat > "$MNT/etc/labkit/image" <<EOF
name=$IMG_NAME
kind=$([ "$RELEASE" = 1 ] && echo release || echo internal)
base=Ubuntu Server 24.04 (OVA)
built=$(date -u +%FT%TZ)
packages=$(cat "$MNT/etc/labkit-pkgcount") (+ $PKGS)
EOF
rm -f "$MNT/etc/labkit-pkgcount"
cat "$MNT/etc/labkit/image"

log "빈 공간 비우기 (vmdk 크기 줄이기)"
fstrim -v "$MNT/boot" || true
fstrim -v "$MNT" || true
cleanup; trap - EXIT

log "streamOptimized vmdk 로 변환"
rm -f "$OUT"
qemu-img convert -O vmdk -o subformat=streamOptimized,adapter_type=lsilogic "$OVL" "$OUT"
rm -f "$OVL"
ls -l "$OUT"; sha256sum "$OUT" | tee "$OUT.sha256"
log "끝"
