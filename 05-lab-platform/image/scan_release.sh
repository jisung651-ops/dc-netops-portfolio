#!/bin/bash
# 배포 전 점검: 이미지(vmdk) 또는 폴더에 개인 정보·비밀이 남았는지 본다. 하나라도 나오면 실패(exit 1).
#
#   sudo ./scan_release.sh image <이미지.vmdk | 어플라이언스.ova>   (OVA 는 풀지 않고 안의 디스크를 읽음)
#        ./scan_release.sh dir   <폴더>
#
# 범용 검사: 메일 주소, 개인 키, 들어 있는 공개 키, 잠기지 않은 암호, 셸 히스토리, known_hosts.
# 개인 패턴(이름·계정·실습 암호 등)은 저장소 밖 파일에 한 줄에 하나씩 둔다:
#   ${LABKIT_PRIVACY_FILE:-~/.config/labkit/privacy.txt}
set -uo pipefail

MODE=${1:?image|dir}
TARGET=${2:?대상}
PRIV=${LABKIT_PRIVACY_FILE:-$HOME/.config/labkit/privacy.txt}
[ -n "${SUDO_USER:-}" ] && [ ! -f "$PRIV" ] && PRIV=$(getent passwd "$SUDO_USER" | cut -d: -f6)/.config/labkit/privacy.txt
FAIL=0
bad(){ echo "  ✗ $*"; FAIL=1; }
ok(){ echo "  ✓ $*"; }

EMAIL='[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.(com|net|org|io|kr|co\.kr|ac\.kr)'
ALLOW_EMAIL='noreply@|example\.(com|org)|@users\.noreply\.github\.com|@(openssh\.com|redhat\.com|ubuntu\.com|canonical\.com|debian\.org|kernel\.org|lists\.[a-z.]+)'

scan_tree(){  # $1 = 루트, 나머지 = 볼 하위 경로
  local root=$1; shift
  local paths=(); for p in "$@"; do [ -e "$root/$p" ] && paths+=("$root/$p"); done
  [ ${#paths[@]} -eq 0 ] && return
  local hits
  # 내장 이미지 저장소(registry)는 공개 이미지 그대로라 원작자 메일 등이 들어 있다 → 글자 검사에서 빼고 목록을 따로 보여 준다
  hits=$(grep -rIEo --exclude-dir=.git --exclude-dir=registry "$EMAIL" "${paths[@]}" 2>/dev/null | grep -Ev "$ALLOW_EMAIL" | head -5)
  [ -n "$hits" ] && bad "메일 주소: $(echo "$hits" | sed "s#$root##" | tr '\n' ' ')" || ok "메일 주소 없음"
  hits=$(grep -rIl --exclude-dir=.git -e 'BEGIN [A-Z ]*PRIVATE KEY' "${paths[@]}" 2>/dev/null | head -5)
  [ -n "$hits" ] && bad "개인 키: $(echo "$hits" | sed "s#$root##" | tr '\n' ' ')" || ok "개인 키 없음"
  if [ -f "$PRIV" ]; then
    local n=0
    while IFS= read -r pat; do
      [ -z "$pat" ] && continue; [ "${pat:0:1}" = "#" ] && continue
      if grep -rIqiF --exclude-dir=.git --exclude-dir=registry -e "$pat" "${paths[@]}" 2>/dev/null; then
        bad "개인 패턴 $((n+1))번째 줄 발견: $(grep -rIliF --exclude-dir=.git --exclude-dir=registry -e "$pat" "${paths[@]}" | sed "s#$root##" | head -3 | tr '\n' ' ')"
      fi
      n=$((n+1))
    done < "$PRIV"
    ok "개인 패턴 ${n}개 검사"
  else
    echo "  · 개인 패턴 파일 없음 ($PRIV) — 범용 검사만"
  fi
}

if [ "$MODE" = dir ]; then
  echo "== 폴더 $TARGET"
  scan_tree "$TARGET" .
  hits=$(grep -rIlE --exclude-dir=.git '^(ssh-rsa|ssh-ed25519|ecdsa-sha2-nistp256) AAAA' "$TARGET" 2>/dev/null | head -5)
  [ -n "$hits" ] && bad "공개 키가 든 파일: $hits" || ok "공개 키 없음"
  exit $FAIL
fi

# ---- 이미지: 읽기 전용으로 붙여서 본다 (build_node_image.sh 와 같은 방식)
NBD=/dev/nbd1; MAP=labkit-scan; MNT=/mnt/labkit-scan
cleanup(){ umount "$MNT/boot" 2>/dev/null; umount "$MNT" 2>/dev/null; dmsetup remove $MAP 2>/dev/null; qemu-nbd -d $NBD >/dev/null 2>&1; }
trap cleanup EXIT
modprobe nbd max_part=8
if [[ "$TARGET" == *.ova ]]; then
  # tar 안 첫 디스크의 위치·크기 → qemu 가 그 구간만 vmdk 로 읽는다
  read -r OFF SIZE NAME < <(python3 -c 'import sys,tarfile
t=tarfile.open(sys.argv[1]); m=next(m for m in t if m.name.endswith(".vmdk")); print(m.offset_data, m.size, m.name)' "$TARGET")
  echo "  · OVA 안 디스크 $NAME (offset $OFF)"
  qemu-nbd -r -c $NBD --image-opts \
    "driver=vmdk,file.driver=raw,file.offset=$OFF,file.size=$SIZE,file.file.driver=file,file.file.filename=$(readlink -f "$TARGET")"
else
  qemu-nbd -r -c $NBD "$TARGET"
fi
sleep 2
META=$(dd if=${NBD}p3 bs=1M count=1 status=none | strings)
EXT=$(echo "$META" | awk '/extent_size =/{v=$3} END{print v}')
PES=$(echo "$META" | awk '/pe_start =/{v=$3} END{print v}')
CNT=$(echo "$META" | awk '/extent_count =/{v=$3} END{print v}')
SEGS=$(echo "$META" | awk '/segment_count =/{v=$3} END{print v}')
[ "$SEGS" = 1 ] || { echo "LV 구간이 $SEGS 개 — 이 스크립트는 1개만 읽음"; exit 2; }
dmsetup create $MAP --readonly --table "0 $((CNT*EXT)) linear ${NBD}p3 $PES"
mkdir -p "$MNT"; mount -o ro,noload /dev/mapper/$MAP "$MNT"; mount -o ro ${NBD}p2 "$MNT/boot"
R=$MNT
echo "== 이미지 $TARGET ($(grep -h '^kind=' $R/etc/labkit/image 2>/dev/null))"
scan_tree "$R" home root etc/labkit etc/cloud etc/netplan etc/ssh etc/hostname etc/hosts opt srv var/log var/lib/labkit
for f in $R/home/*/.ssh/authorized_keys $R/root/.ssh/authorized_keys; do
  [ -s "$f" ] && bad "authorized_keys 에 키 $(wc -l < "$f")개: ${f#$R}"
done; ok "authorized_keys 확인"
for f in $R/home/*/.bash_history $R/root/.bash_history $R/home/*/.ssh/known_hosts $R/root/.ssh/known_hosts; do
  [ -e "$f" ] && bad "남은 흔적: ${f#$R}"
done; ok "히스토리·known_hosts 확인"
awk -F: '$2 ~ /^\$/ {print $1}' $R/etc/shadow | while read -r u; do echo "  ✗ 잠기지 않은 암호: $u"; done
awk -F: '$2 ~ /^\$/' $R/etc/shadow | grep -q . && FAIL=1 || ok "암호 잠김 (키로만 접속)"
MID=$(cat $R/etc/machine-id 2>/dev/null)
[ -z "$MID" ] || [ "$MID" = uninitialized ] && ok "machine-id 비움" || bad "machine-id 가 남음"
for f in etc/labkit/labkit.yml etc/labkit/secret.env etc/labkit/node.json var/lib/labkit/setup-code var/lib/labkit/.ssh; do
  [ -e "$R/$f" ] && bad "찍어낸 VM 흔적: /$f"
done; ok "labkit 설정·비밀·키 흔적 확인"
ls $R/etc/ssh/ssh_host_* >/dev/null 2>&1 && bad "SSH 호스트 키가 남음" || ok "SSH 호스트 키 없음"
ls $R/var/lib/cloud/instances >/dev/null 2>&1 && bad "cloud-init 인스턴스 흔적" || ok "cloud-init 깨끗"
REPOS=$R/var/lib/labkit/registry/docker/registry/v2/repositories
if [ -d "$REPOS" ]; then
  echo "  · 내장 저장소 이미지 (공개 이미지인지 눈으로 확인):"
  for t in $(cd "$REPOS" && ls -d */_manifests/tags/* */*/_manifests/tags/* 2>/dev/null); do
    echo "      ${t%%/_manifests*}:${t##*/}"
  done
fi
[ $FAIL = 0 ] && echo "결과: 통과" || echo "결과: 실패"
exit $FAIL
