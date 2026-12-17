"""Zabbix 맵 아이콘 만들기 (12/03: 기본 아이콘 대신 깔끔하게, 벤더 구분)

모양 = 역할 (표준 기호: 스파인 = L3 스위치, 리프·스위치, 보더, BGW, 라우터, 방화벽, 서버)
색 = 벤더 (Cisco 파랑 · Arista 호박색 · 서버 회색), 방화벽만 붉은색 (12/04), 바탕 = Zabbix 다크 테마 위젯 색
실행:  python make_icons.py          → MFO_*.svg 저장
PNG:  Chrome 으로 투명 배경 캡처 (64×64, 구름 112×72) — views.py 가 icons/*.png 를 Zabbix 이미지로 올림
  CH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
  printf '<html><body style="margin:0">%s</body></html>' "$(cat X.svg)" > w.html
  "$CH" --headless=new --default-background-color=00000000 --window-size=64,64 --screenshot=$PWD/X.png file://$PWD/w.html
"""
import json, math
C = {"fw": "#E5534B", "cisco": "#5AA9E0", "arista": "#E3A857", "neutral": "#C9CED6"}
W = 2.6
def ln(x1,y1,x2,y2,c,w=W): return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" stroke-width="{w}" stroke-linecap="butt"/>'
def arrow(x1,y1,x2,y2,c,h=6.5,w=W):
    d=math.hypot(x2-x1,y2-y1); ux,uy=(x2-x1)/d,(y2-y1)/d; bx,by=x2-ux*h,y2-uy*h; px,py=-uy*h*0.6,ux*h*0.6
    return ln(x1,y1,bx,by,c,w)+f'<polygon points="{x2},{y2} {bx+px:.2f},{by+py:.2f} {bx-px:.2f},{by-py:.2f}" fill="{c}"/>'
def box(x,y,w,h,c,sw=W): return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="{c}" stroke-width="{sw}" stroke-linejoin="miter"/>'
def G(role,c):
    if role=="spine":   # 멀티레이어 스위치: 사각 + 바깥으로 4방향
        return box(22,22,20,20,c)+arrow(32,22,32,6,c,h=8,w=3)+arrow(32,42,32,58,c,h=8,w=3)+arrow(22,32,6,32,c,h=8,w=3)+arrow(42,32,58,32,c,h=8,w=3)
    if role=="leaf":    # 워크그룹 스위치: 가로 상자 + 교차 화살표
        return box(10,20,44,24,c)+arrow(16,28,48,28,c)+arrow(48,37,16,37,c)
    if role=="border":  # 스위치 + 위로 나가는 화살표
        return box(10,30,44,20,c)+arrow(16,37,48,37,c,h=5.5)+arrow(48,44,16,44,c,h=5.5)+arrow(32,28,32,8,c)
    if role=="bgw":     # 경계선을 가로지르는 양방향 = 사이트 간 관문
        return box(10,14,44,36,c)+ln(32,14,32,50,c,1.6)+arrow(16,27,50,27,c)+arrow(48,38,14,38,c)
    if role=="router":  # 표준 라우터: 원 + X 방향 화살표 4개(2 안쪽, 2 바깥쪽)
        return (f'<circle cx="32" cy="32" r="24" fill="none" stroke="{c}" stroke-width="{W}"/>'
          +arrow(17,17,29,29,c,h=7.5,w=3)+arrow(47,47,35,35,c,h=7.5,w=3)+arrow(35,29,47,17,c,h=7.5,w=3)+arrow(29,35,17,47,c,h=7.5,w=3))
    if role=="switch":  # L2 스위치
        return box(10,20,44,24,c)+arrow(16,28,48,28,c)+arrow(48,37,16,37,c)
    if role=="fw":
        s=box(12,15,40,34,c)
        for y in (26.3,37.6): s+=ln(12,y,52,y,c,2)
        for x in (25.3,38.6): s+=ln(x,15,x,26.3,c,2)+ln(x,37.6,x,49,c,2)
        for x in (18.6,32,45.3): s+=ln(x,26.3,x,37.6,c,2)
        return s
    if role=="server":
        s=box(20,10,24,44,c)
        for y in (20,30,40): s+=ln(20,y,44,y,c,2)
        s+=f'<rect x="36" y="14" width="4" height="2.5" fill="{c}"/><rect x="36" y="24" width="4" height="2.5" fill="{c}"/><rect x="36" y="34" width="4" height="2.5" fill="{c}"/>'
        return s
def tile(role,c):
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64"><rect x="1.5" y="1.5" width="61" height="61" rx="2" fill="#33373C" stroke="#4A5058" stroke-width="1.5"/>{G(role,c)}</svg>'
def cloud(text="INTERNET"):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="112" height="72" viewBox="0 0 112 72">
<path d="M30 62h54a20 20 0 0 0 3-39.8A26 26 0 0 0 38 17a18 18 0 0 0-26 16A15 15 0 0 0 30 62z" fill="#33373C" stroke="#8C949E" stroke-width="1.8"/>
<text x="56" y="48" text-anchor="middle" font-family="Arial,Helvetica" font-size="13" font-weight="600" fill="#C9CED6" letter-spacing=".5">{text}</text></svg>'''
ICONS = {
 "MFO_spine_cisco": tile("spine",C["cisco"]), "MFO_leaf_cisco": tile("leaf",C["cisco"]), "MFO_bgw_cisco": tile("bgw",C["cisco"]),
 "MFO_leaf_arista": tile("leaf",C["arista"]), "MFO_border_arista": tile("border",C["arista"]),
 "MFO_router_cisco": tile("router",C["cisco"]), "MFO_switch_cisco": tile("switch",C["cisco"]), "MFO_fw_cisco": tile("fw",C["fw"]),
 "MFO_server": tile("server",C["neutral"]), "MFO_cloud_internet": cloud(),
}


def cloud_plain():
    import re
    return re.sub(r"<text.*?</text>", "", cloud(), flags=re.S)


ICONS["MFO_cloud"] = cloud_plain()
ICONS["MFO_cloud_dci"] = cloud("DCI")         # 12/03: 사이트 맵 BGW 위 — 다른 사이트로 가는 DCI          # 전체 맵의 사이트·관리망(하위 맵) 구름

if __name__ == "__main__":
    for k, v in ICONS.items():
        open(f"{k}.svg", "w").write(v)
    print(len(ICONS), "개 저장")
