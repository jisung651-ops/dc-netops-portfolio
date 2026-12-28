"""제조사(플랫폼)별 정의. 이미지 이름 앞부분으로 플랫폼을 고른다.

호환 표(COMPAT)는 실제로 끝까지(Day-0 → 테넌트 → 호스트 ping) 돌려 본 조합만 verified 로 적는다.
같은 계열의 다른 버전은 'untested' — 시도는 되지만 보장하지 않는다.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Platform:
    name: str            # 내부 이름 (템플릿 폴더)
    label: str
    template: str        # PNET 템플릿
    prefix: str          # PNET 이미지 이름 앞부분
    cpu: int
    ram: int             # MB
    ethernet: int        # PNET 기본 NIC 수 (0번은 관리 포트)
    icon: str
    min_password: int    # 첫 부팅이 받아 주는 최소 암호 길이

    def ifname(self, i):
        """PNET 인터페이스 번호 → 장비 인터페이스 이름 (0번 = 관리)"""
        if self.name == "nxos":
            return "mgmt0" if i == 0 else f"Ethernet1/{i}"
        if self.name == "eos":
            return "Management1" if i == 0 else f"Ethernet{i}"
        return f"eth{i}"


PLATFORMS = {
    "nxos": Platform("nxos", "Cisco NX-OSv 9000", "nxosv9k", "nxosv9k-", 2, 8192, 8, "Nexus7K.png", 8),
    "eos": Platform("eos", "Arista vEOS", "veos", "veos-", 2, 3072, 9, "AristaSW.png", 1),
}
HOST = Platform("vpcs", "VPCS (PNET 내장)", "vpcs", "", 1, 0, 1, "Desktop.png", 0)

# 이미지 → 역할별 검증 상태. 시험 결과는 README "패브릭" 절에 있다.
COMPAT = {
    "nxosv9k-10.3.8-lite": {"spine": "verified", "leaf": "verified"},
    "nxosv9k-10.2.4": {"spine": "verified", "leaf": "verified"},
    "veos-4.29.2F": {"spine": "verified", "leaf": "verified"},
    "veos-4.25.7M": {"spine": "untested", "leaf": "verified"},
}


def of_image(image):
    for p in PLATFORMS.values():
        if image.startswith(p.prefix):
            return p
    raise ValueError(f"지원하지 않는 이미지: {image} (지원: " + ", ".join(p.prefix + "*" for p in PLATFORMS.values()) + ")")


def status(image, role):
    """verified · untested · unsupported"""
    try:
        of_image(image)
    except ValueError:
        return "unsupported"
    return COMPAT.get(image, {}).get(role, "untested")


def catalog(available):
    """PNET 에 있는 이미지 목록 → 역할별 호환 표 (첫 설정·`fabric images` 용)"""
    rows = []
    for img in sorted(available):
        try:
            p = of_image(img)
        except ValueError:
            continue
        rows.append({"image": img, "platform": p.label,
                     "spine": status(img, "spine"), "leaf": status(img, "leaf")})
    missing = [img for img in COMPAT if img not in available]
    return rows, missing
