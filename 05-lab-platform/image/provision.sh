#!/bin/bash
# labkit 이미지 내부 준비 — build_node_image.sh 가 chroot 안에서 실행한다 (직접 실행하지 말 것).
#
# 환경 변수: LK_PKGS (넣을 패키지), LK_USER (기본 사용자)
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
APT=(apt-get -y -qq -o Dpkg::Options::=--force-confold)

# VM 에 필요 없는 것: 실물 장비용 펌웨어·추가 모듈·헤더, 스냅, 모뎀, 인터넷 전제 자동 업데이트
PURGE=(linux-generic linux-image-generic linux-headers-generic linux-firmware
       snapd modemmanager unattended-upgrades)
OFF=(apt-daily.timer apt-daily-upgrade.timer motd-news.timer fwupd-refresh.timer
     multipathd.service multipathd.socket)
NEED_MODULES=(vmxnet3 vmw_pvscsi mptspi)

installed(){ dpkg-query -W -f='${Package}\n' "$@" 2>/dev/null || true; }

echo "== 업데이트·패키지"
apt-get -qq update
"${APT[@]}" dist-upgrade
# linux-virtual = 같은 커널에 VM 용 모듈만 (펌웨어·추가 모듈 없음)
# shellcheck disable=SC2086
"${APT[@]}" install $LK_PKGS linux-virtual

echo "== VM 에 필요 없는 것 지우기"
K=$(ls /lib/modules | sort -V | tail -1)
mapfile -t EXTRA < <(installed 'linux-modules-extra-*' 'linux-headers-*')
# 최신 커널 하나만 남긴다. 옛 커널 버전이 빌드 호스트의 실행 중 커널과 같으면 커널 패키지가
# 삭제를 거부하므로, 이 단계에서만 uname -r 을 다른 값으로 보이게 한다.
mapfile -t OLDK < <(installed 'linux-image-[0-9]*' 'linux-modules-[0-9]*' | grep -v -- "$K" || true)
printf '#!/bin/sh\n[ "$1" = -r ] && { echo labkit-build; exit 0; }\nexec /usr/bin/uname "$@"\n' \
  > /usr/local/bin/uname
chmod 755 /usr/local/bin/uname
PATH=/usr/local/bin:$PATH "${APT[@]}" purge "${PURGE[@]}" "${EXTRA[@]}" "${OLDK[@]}"
PATH=/usr/local/bin:$PATH "${APT[@]}" autoremove --purge
rm -f /usr/local/bin/uname
rm -rf /var/lib/snapd /snap /var/snap /var/cache/snapd

echo "== 서비스"
systemctl disable "${OFF[@]}" >/dev/null 2>&1 || true
systemctl mask "${OFF[@]}" >/dev/null 2>&1 || true
sed -i 's/^ENABLED=.*/ENABLED=0/' /etc/default/motd-news 2>/dev/null || true
systemctl enable docker chrony open-vm-tools >/dev/null 2>&1 || true
usermod -aG docker "${LK_USER:-ubuntu}"

echo "== 점검: 커널 하나, VM 드라이버"
ls /boot/vmlinuz-*
[ "$(ls /boot/vmlinuz-* | wc -l)" = 1 ] || { echo "커널이 하나가 아님"; exit 1; }
for m in "${NEED_MODULES[@]}"; do
  modinfo -k "$K" "$m" >/dev/null 2>&1 || { echo "모듈 없음: $m"; exit 1; }
done
[ -s "/boot/initrd.img-$K" ] || { echo "initrd 없음"; exit 1; }

apt-get -qq clean
dpkg -l | grep -c '^ii' > /etc/labkit-pkgcount
echo "커널 $K, 패키지 $(cat /etc/labkit-pkgcount)개"
