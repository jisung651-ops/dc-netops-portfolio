#!/usr/bin/env python3
"""README 그림을 SVG 로 만든다. PNG 는 render.sh (headless Chrome, 2배) 로 굽는다.

그림 안에는 장비 이름과 짧은 묶음 이름만 둔다. 설명은 README 본문에서 한다.
"""
import os

OUT = os.path.dirname(os.path.abspath(__file__))
FONT = "Pretendard, 'Apple SD Gothic Neo', 'Noto Sans KR', 'Segoe UI', sans-serif"
MONO = "'JetBrains Mono', 'SF Mono', Menlo, Consolas, monospace"
INK, MUTED, LINE, FAINT = "#1f2328", "#57606a", "#9aa3ad", "#d8dee4"
# 채도 낮은 색 몇 개로 역할만 나눔: Nexus 남색, Arista 테라코타, 라우터 · 방화벽 회색, 관리망 청록, DCI 자두색
VENDOR = {"nx": "#2c5282", "eos": "#c05a3c", "iol": "#7d8590", "fw": "#7d8590", "srv": "#2a7c76"}
MGMT, DCI, CHANGE = "#2a7c76", "#7b4f8e", "#b4533c"
PAGE, GROUP, CARD, TAGTXT = "#ffffff", "#f7f8fa", "#fefefe", "#fdfdfd"   # 다크 변환 때 서로 다른 색으로 바꾸려고 값을 조금씩 다르게 둠
# 다크 테마: 같은 그림의 색만 바꿈 (GitHub 다크 배경 #0d1117 기준, 역할 색은 조금 밝게)
DARK = {PAGE: "#0d1117", GROUP: "#151b23", CARD: "#1c2330", TAGTXT: "#0d1117", INK: "#e6edf3", MUTED: "#9198a1",
        LINE: "#5d6773", FAINT: "#30363d", "#2c5282": "#79a6e0", "#c05a3c": "#e48a68", "#7d8590": "#8b949e",
        MGMT: "#45b5aa", DCI: "#b991d4", CHANGE: "#e0876a"}


class Svg:
    def __init__(self, w, h):
        self.w, self.h, self.body = w, h, []

    def add(self, s):
        self.body.append(s)

    def text(self, x, y, s, size=12, color=INK, weight=400, anchor="start", mono=False):
        f = MONO if mono else FONT
        self.add(f'<text x="{x}" y="{y}" font-family="{f}" font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}">{s}</text>')

    def line(self, x1, y1, x2, y2, color=LINE, width=1.2, dash=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{width}"{d}/>')

    def path(self, d, color=LINE, width=1.2, dash=None):
        ds = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{ds}/>')

    def group(self, x, y, w, h, label, sub=None):
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{GROUP}" stroke="{FAINT}"/>')
        self.text(x + 14, y + 24, label, 14, INK, 600)
        if sub:
            self.text(x + 14, y + 41, sub, 11.5, MUTED)

    def node(self, cx, cy, name, kind="nx", w=104, h=28, tag=None, ip=None):
        x, y = cx - w / 2, cy - h / 2
        c = VENDOR[kind]
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="{CARD}" stroke="{FAINT}"/>')
        self.add(f'<rect x="{x}" y="{y}" width="3" height="{h}" rx="1.5" fill="{c}"/>')
        if name:
            self.text(cx + 2, cy + 4, name, 11.5, INK, 500, "middle", mono=True)
        if tag:
            self.add(f'<rect x="{x + w - 30}" y="{y - 9}" width="30" height="15" rx="7.5" fill="{INK}"/>')
            self.text(x + w - 15, y + 2, tag, 9, TAGTXT, 600, "middle")
        if ip:
            self.text(cx, y + h + 13, ip, 10, MUTED, 400, "middle", mono=True)
        return (cx, cy, w, h)

    def chip(self, x, cy, name, octet, kind="nx", w=150, h=26):
        """왼쪽 끝 x 기준. 이름은 왼쪽, 관리 IP 끝자리는 오른쪽"""
        y = cy - h / 2
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="{CARD}" stroke="{FAINT}"/>')
        self.add(f'<rect x="{x}" y="{y}" width="3" height="{h}" rx="1.5" fill="{VENDOR[kind]}"/>')
        self.text(x + 14, cy + 4, name, 11.5, INK, 500, mono=True)
        self.text(x + w - 10, cy + 4, octet, 11, MUTED, 400, "end", mono=True)

    def box(self, x, y, w, h, title, lines=(), kind=None):
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{CARD}" stroke="{FAINT}"/>')
        if kind:
            self.add(f'<rect x="{x}" y="{y}" width="3" height="{h}" rx="1.5" fill="{VENDOR.get(kind, kind)}"/>')
        self.text(x + 16, y + 24, title, 13, INK, 600)
        for i, ln in enumerate(lines):
            self.text(x + 16, y + 44 + 17 * i, ln, 11.5, MUTED)

    def arrow(self, pts, color=None, width=1.5, dash=None):
        """꺾은선 화살표. pts = [(x, y), ...], 끝점에 삼각형"""
        color = color or MUTED
        d = "M" + " L".join(f"{x},{y}" for x, y in pts)
        self.path(d, color=color, width=width, dash=dash)
        (x1, y1), (x2, y2) = pts[-2], pts[-1]
        import math
        a = math.atan2(y2 - y1, x2 - x1)
        p1 = (x2 - 9 * math.cos(a - 0.4), y2 - 9 * math.sin(a - 0.4))
        p2 = (x2 - 9 * math.cos(a + 0.4), y2 - 9 * math.sin(a + 0.4))
        self.add(f'<polygon points="{x2},{y2} {p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}" fill="{color}"/>')

    def badge(self, x, y, n):
        self.add(f'<circle cx="{x}" cy="{y}" r="10" fill="{INK}"/>')
        self.text(x, y + 4, str(n), 11, TAGTXT, 700, "middle")

    def save(self, name):
        s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}">'
             f'<rect width="100%" height="100%" fill="{PAGE}"/>' + "".join(self.body) + "</svg>\n")
        open(os.path.join(OUT, name), "w", encoding="utf-8").write(s)
        d = s
        for k, v in DARK.items():
            d = d.replace(f'"{k}"', f'"{v}"')
        open(os.path.join(OUT, name.replace(".svg", "-dark.svg")), "w", encoding="utf-8").write(d)


def link(s, a, b, **kw):
    """위 장비 아래 변 → 아래 장비 위 변"""
    (ax, ay, _, ah), (bx, by, _, bh) = a, b
    if ay < by:
        s.line(ax, ay + ah / 2, bx, by - bh / 2, **kw)
    else:
        s.line(ax, ay - ah / 2, bx, by + bh / 2, **kw)


def peer(s, a, b):
    (ax, ay, aw, _), (bx, by, bw, _) = a, b
    s.line(ax + aw / 2, ay, bx - bw / 2, by, color=MUTED, width=1, dash="3 3")


def legend(s, x, y, items):
    for kind, label in items:
        if kind in VENDOR:
            s.add(f'<rect x="{x}" y="{y - 9}" width="10" height="10" rx="2" fill="{VENDOR[kind]}"/>')
            x += 16
        else:
            st = {"chg": (CHANGE, 1.5, "5 4"), "under": (LINE, 1.2, None), "peer": (MUTED, 1, "3 3"), "dci": (DCI, 2, None),
                  "lease": (INK, 2.2, None), "oob": (MUTED, 1, "5 4")}[kind]
            s.line(x, y - 4, x + 22, y - 4, color=st[0], width=st[1], dash=st[2])
            x += 28
        s.text(x, y, label, 11, MUTED)
        x += 22 + sum(12 if ord(ch) > 0x3000 else 6.2 for ch in label)


# ---------------------------------------------------------------------------
def fabric():
    s = Svg(1290, 480)
    Y1, Y2, Y3 = 118, 238, 362
    # Site A
    s.group(16, 16, 590, 396, "Site A", "서울")
    s.text(32, 80, "1세대 Spine-Leaf", 11.5, MUTED)
    s.text(430, 80, "2세대 VXLAN EVPN", 11.5, MUTED)
    s.line(412, 68, 412, 396, color=FAINT, dash="2 4")
    ssp1, ssp2 = s.node(130, Y1, "A-SSP-1", w=92), s.node(280, Y1, "A-SSP-2", w=92)
    osp, nsp = s.node(110, Y2, "A-OLD-SP-1", w=100), s.node(300, Y2, "A-NEW-SP-1", w=100)
    ol1, ol2 = s.node(60, Y3, "A-OLD-LF-1", w=86), s.node(156, Y3, "A-OLD-LF-2", w=86)
    nl1, nl2 = s.node(258, Y3, "A-NEW-LF-1", w=86), s.node(354, Y3, "A-NEW-LF-2", w=86)
    for a in (ssp1, ssp2):
        for b in (osp, nsp):
            link(s, a, b)
    for b in (ol1, ol2):
        link(s, osp, b)
    for b in (nl1, nl2):
        link(s, nsp, b)
    peer(s, ol1, ol2)
    peer(s, nl1, nl2)
    abgw = s.node(506, Y1, "A-BGW-1", w=92)
    esp = s.node(506, Y2, "A-EVPN-SP-1", w=104)
    el1, el2 = s.node(456, Y3, "A-EVPN-LF-1", w=92), s.node(556, Y3, "A-EVPN-LF-2", w=92)
    link(s, abgw, esp)
    link(s, esp, el1)
    link(s, esp, el2)
    peer(s, el1, el2)
    # DCI
    s.group(620, 16, 112, 200, "DCI", "본사 백본")
    d1, d2 = s.node(676, 100, "DCI-R1", "iol", w=84), s.node(676, 168, "DCI-R2", "iol", w=84)
    # Site B
    s.group(746, 16, 374, 396, "Site B", "부산")
    bbgw = s.node(798, Y1, "B-BGW-1", w=88)
    sp1, sp2 = s.node(878, Y2, "B-SP-1", w=80), s.node(1028, Y2, "B-SP-2", w=80)
    xs = [790, 862, 934, 1010, 1082]
    lf1, lf2 = s.node(xs[0], Y3, "B-LF-1", "eos", w=66), s.node(xs[1], Y3, "B-LF-2", "eos", w=66)
    lf3 = s.node(xs[2], Y3, "B-LF-3", "eos", w=66, tag="ZTP")
    bl1, bl2 = s.node(xs[3], Y3, "B-BL-1", "eos", w=66), s.node(xs[4], Y3, "B-BL-2", "eos", w=66)
    for a in (sp1, sp2):
        link(s, bbgw, a)
        for b in (lf1, lf2, lf3, bl1, bl2):
            link(s, a, b)
    peer(s, lf1, lf2)
    # DCI 링크: BGW 두 대 ↔ DCI 라우터 두 대
    for d in (d1, d2):
        s.line(abgw[0] + 46, abgw[1], d[0] - 42, d[1], color=DCI, width=2)
        s.line(bbgw[0] - 44, bbgw[1], d[0] + 42, d[1], color=DCI, width=2)
    # 외부망 (위가 인터넷)
    s.group(1134, 16, 140, 396, "외부망", None)
    L, R = 1170, 1240
    left = [s.node(L, 104, "SW-2", "iol", w=52, h=26), s.node(L, 164, "FW-2", "fw", w=52, h=26),
            s.node(L, 224, "SW-4", "iol", w=52, h=26), s.node(L, 284, "RT-2", "iol", w=52, h=26)]
    right = [s.node(R, 104, "SW-1", "iol", w=52, h=26), s.node(R, 164, "FW-1", "fw", w=52, h=26),
             s.node(R, 224, "SW-3", "iol", w=52, h=26), s.node(R, 284, "RT-1", "iol", w=52, h=26)]
    for col in (left, right):
        for a, b in zip(col, col[1:]):
            link(s, a, b)
    for a, b in zip(left[:3], right[:3]):
        peer(s, a, b)
    s.line(L, 91, L, 72)
    s.line(R, 91, R, 72)
    s.line(L - 14, 72, R + 14, 72, color=MUTED, width=2)
    s.text((L + R) / 2, 62, "인터넷", 11, MUTED, 500, "middle")
    s.line(bl1[0], bl1[1] - 14, left[3][0], left[3][1] + 13)
    s.line(bl2[0], bl2[1] - 14, right[3][0], right[3][1] + 13)
    legend(s, 20, 452, [("nx", "Nexus 9000v"), ("eos", "Arista vEOS"), ("iol", "IOL · ASAv"),
                        ("under", "언더레이"), ("peer", "vPC · MLAG 피어"), ("dci", "DCI")])
    s.save("fabric-topology.svg")


def mgmt():
    s = Svg(1290, 664)
    BLUE = MGMT
    # 운영자 접속망
    s.add(f'<rect x="16" y="16" width="1258" height="34" rx="8" fill="{GROUP}" stroke="{FAINT}"/>')
    s.text(32, 38, "운영자 접속망", 12.5, INK, 600)
    s.text(124, 38, "10.99.34.0/24", 11.5, MUTED, 400, mono=True)

    def site(x, w, title, sub, srv, srv_ip, uplink, subnet, cols, rtr, rtr_ip):
        s.group(x, 70, w, 430, title, sub)
        cx = x + w / 2
        s.line(cx, 50, cx, 118, color=MUTED, width=1, dash="5 4")
        s.text(cx + 8, 108, uplink, 10.5, MUTED, 400, mono=True)
        sv = s.node(cx, 140, srv, "srv", w=170, h=30)
        s.text(cx, 170, srv_ip, 10.5, MUTED, 400, "middle", mono=True)
        bar = 196
        s.line(x + 18, bar, x + w - 18, bar, color=BLUE, width=3)
        s.text(x + w - 20, bar - 7, subnet, 10.5, BLUE, 500, "end", mono=True)
        s.line(cx, 176, cx, bar, color=INK, width=1.4)
        for cxl, label, items in cols:
            s.text(cxl, 226, label, 11.5, MUTED)
            bus = cxl - 12
            last = 250 + 32 * (len(items) - 1)
            s.line(bus, bar, bus, last, color=BLUE, width=1.4)
            for i, (n, o, k) in enumerate(items):
                y = 250 + 32 * i
                s.line(bus, y, cxl, y, color=BLUE, width=1.4)
                s.chip(cxl, y, n, o, k, w=146 if len(n) > 9 else (104 if n.startswith("DCI") else 128))
        s.line(cx, bar, cx, 560 - 20, color=INK, width=1.6)
        r = s.node(cx, 560, "", "iol", w=124, h=40)
        s.text(cx + 2, 557, rtr, 11.5, INK, 500, "middle", mono=True)
        s.text(cx + 2, 573, rtr_ip, 10.5, MUTED, 400, "middle", mono=True)
        return r

    ra = site(16, 470, "Site A", "서울 · 관리 대상 13", "MGMT-SRV-A", "10.255.1.10", ".112", "10.255.1.0/24",
              [(44, "1세대 Spine-Leaf", [("A-SSP-1", ".11", "nx"), ("A-SSP-2", ".12", "nx"), ("A-OLD-SP-1", ".21", "nx"), ("A-NEW-SP-1", ".23", "nx"),
                                       ("A-NEW-LF-1", ".45", "nx"), ("A-NEW-LF-2", ".46", "nx"), ("A-OLD-LF-1", ".51", "nx"), ("A-OLD-LF-2", ".52", "nx")]),
               (282, "2세대 VXLAN EVPN", [("A-BGW-1", ".61", "nx"), ("A-EVPN-SP-1", ".25", "nx"), ("A-EVPN-LF-1", ".41", "nx"), ("A-EVPN-LF-2", ".42", "nx")])],
              "MGMT-R-A", "10.255.1.1")
    rn = site(500, 290, "본사 NOC", "관리 대상 3", "MGMT-SRV-CENTRAL", "10.255.0.10", ".111", "10.255.0.0/24",
              [(530, "DCI 라우터", [("DCI-R1", ".31", "iol"), ("DCI-R2", ".32", "iol")])],
              "MGMT-R-NOC", "10.255.0.1")
    rb = site(804, 470, "Site B", "부산 · 관리 대상 18", "MGMT-SRV-B", "10.255.2.10", ".113", "10.255.2.0/24",
              [(832, "패브릭", [("B-BGW-1", ".61", "nx"), ("B-SP-1", ".21", "nx"), ("B-SP-2", ".22", "nx"), ("B-LF-1", ".41", "eos"),
                              ("B-LF-2", ".42", "eos"), ("B-LF-3", ".43", "eos"), ("B-BL-1", ".51", "eos"), ("B-BL-2", ".52", "eos")]),
               (1070, "외부망", [("EXT-B-SW-1", ".71", "iol"), ("EXT-B-SW-2", ".72", "iol"), ("EXT-B-SW-3", ".73", "iol"), ("EXT-B-SW-4", ".74", "iol"),
                               ("EXT-B-FW-1", ".75", "fw"), ("EXT-B-FW-2", ".76", "fw"), ("EXT-B-RT-1", ".77", "iol"), ("EXT-B-RT-2", ".78", "iol")])],
              "MGMT-R-B", "10.255.2.1")
    # 관리 전용선 (OSPF 삼각형)
    s.line(ra[0] + 62, 560, rn[0] - 62, 560, color=INK, width=2.2)
    s.line(rn[0] + 62, 560, rb[0] - 62, 560, color=INK, width=2.2)
    s.path(f"M{ra[0]},{580} L{ra[0]},{618} L{rb[0]},{618} L{rb[0]},{580}", color=INK, width=2.2)
    s.text((ra[0] + rn[0]) / 2, 552, "10.255.255.0/30", 10.5, MUTED, 400, "middle", mono=True)
    s.text((rn[0] + rb[0]) / 2, 552, "10.255.255.4/30", 10.5, MUTED, 400, "middle", mono=True)
    s.text((ra[0] + rb[0]) / 2, 610, "10.255.255.8/30", 10.5, MUTED, 400, "middle", mono=True)
    legend(s, 20, 650, [("nx", "Cisco Nexus"), ("eos", "Arista"), ("iol", "IOL 라우터 · ASAv"), ("srv", "관리 서버"),
                        ("lease", "관리 전용선 (OSPF)"), ("oob", "운영자 접속망")])
    s.save("mgmt-network.svg")


def canvas():
    s = Svg(1290, 500)
    # CENTRAL 관리 서버 묶음
    s.add(f'<rect x="236" y="20" width="726" height="340" rx="10" fill="{GROUP}" stroke="{FAINT}" stroke-dasharray="4 4"/>')
    s.text(252, 44, "CENTRAL 관리 서버", 12.5, INK, 600)
    s.text(380, 44, "10.99.34.111", 11, MUTED, 400, mono=True)
    s.box(20, 70, 190, 96, "시작", ["Zabbix 장애 목록", "운영자 질문 · 고객 신고 문장", "자동 진단 (선택)"], "iol")
    s.box(262, 70, 200, 96, "캔버스 서버 :8090", ["웹 화면 · 카드 · 실시간 로그", "진단 기록 (재생 가능)"], "srv")
    s.box(504, 70, 200, 96, "Claude Code", ["헤드리스 실행 (claude -p)", "내장 도구 끔, netmcp 만"], "nx")
    s.box(746, 70, 200, 96, "netmcp", ["MCP 서버, 읽기 전용 도구 14개", "show 허용 목록 · 비밀 가림"], "nx")
    s.box(1010, 40, 260, 62, "장비 25대", ["NX-API · eAPI · IOS SSH (읽기 계정)"], "eos")
    s.box(1010, 118, 260, 62, "Zabbix", ["장애 · 항목 · 이력 조회"], "iol")
    s.box(1010, 196, 260, 62, "MFO", ["정책 · 드리프트 · 미리보기"], "srv")
    # 읽기 흐름
    s.arrow([(210, 118), (262, 118)]); s.badge(236, 100, 1)
    s.arrow([(462, 118), (504, 118)]); s.badge(483, 100, 2)
    s.arrow([(704, 118), (746, 118)]); s.badge(725, 100, 3)
    for y in (71, 149, 227):
        s.arrow([(946, 118), (978, 118), (978, y), (1010, y)])
    s.badge(978, 98, 4)
    # 조치: 카드 → 사람 승인 → MFO → 장비
    s.box(262, 246, 440, 78, "운영자", ["조치안 카드에서 장비 미리보기 → 승인 · 적용 (변경 사유 필수)", "적용 뒤 AI 가 같은 방법으로 다시 확인"], "eos")
    s.arrow([(362, 166), (362, 246)], color=CHANGE, dash="5 4"); s.badge(362, 206, 5)
    s.arrow([(702, 285), (1140, 285), (1140, 258)], color=CHANGE, dash="5 4"); s.badge(920, 285, 6)
    s.text(930, 307, "승인한 뒤에만 MFO 로 적용", 11, CHANGE, 500, "middle")
    # 같은 netmcp 를 쓰는 다른 입구
    s.box(262, 392, 260, 62, "맥의 Claude Code", ["VS Code 대화창에서 바로 조회"], "nx")
    s.box(560, 392, 260, 62, "명령줄 · API 예제", ["diagnose.sh · Anthropic SDK"], "iol")
    s.arrow([(392, 392), (392, 374), (846, 374), (846, 166)])
    s.line(690, 392, 690, 374, color=MUTED, width=1.5)
    s.text(858, 380, "ssh · stdio 로 같은 netmcp", 11, MUTED)
    legend(s, 20, 488, [("under", "조회 (읽기)"), ("chg", "장비 변경 (승인 뒤)")])
    s.save("ai-canvas-architecture.svg")


if __name__ == "__main__":
    fabric()
    mgmt()
    canvas()
