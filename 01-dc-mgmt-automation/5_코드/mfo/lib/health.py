"""배포 전 · 후 패브릭 상태 확인 (pre/post check, 12/02)

장비 API(NX-API · eAPI, 계정 mfo, 읽기 명령만)로 장비별 세 가지 수를 센다.
  ospf  OSPF FULL 이웃 수          (언더레이)
  evpn  EVPN BGP Established 수    (오버레이 제어 평면)
  nve   VXLAN 상대 VTEP 수          (오버레이 데이터 평면 터널)
배포 전에 한 번, 배포 뒤에 한 번 재서 줄어든 장비 · 항목을 돌려준다.
9000v 는 OSPF 가 잠깐씩 흔들리므로(12/02 Site A) 줄어든 것만 다시 재서(최대 3번, 20초 간격) 계속 줄어 있을 때만 "감소"로 본다.
"""
import base64
import concurrent.futures as cf
import json
import re
import ssl
import time
import urllib.request

CTX = ssl._create_unverified_context()
CMDS = {
    "nxos": {"ospf": "show ip ospf neighbors", "evpn": "show bgp l2vpn evpn summary", "nve": "show nve peers"},
    "eos": {"ospf": "show ip ospf neighbor", "evpn": "show bgp evpn summary", "nve": "show vxlan vtep"},
}
KO = {"ospf": "OSPF FULL", "evpn": "EVPN 세션", "nve": "VTEP"}


def _call(dev, cmd, user, pw, timeout):
    auth = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()
    if dev["platform"] == "eos":
        body = {"jsonrpc": "2.0", "method": "runCmds", "id": 1, "params": {"version": 1, "cmds": [cmd], "format": "text"}}
        url = f"https://{dev['mgmt_ip']}/command-api"
    else:
        body = {"ins_api": {"version": "1.0", "type": "cli_show_ascii", "chunk": "0", "sid": "1", "input": cmd, "output_format": "json"}}
        url = f"https://{dev['mgmt_ip']}/ins"
    r = urllib.request.Request(url, json.dumps(body).encode(), {"Authorization": auth, "Content-Type": "application/json"})
    o = json.load(urllib.request.urlopen(r, context=CTX, timeout=timeout))
    if dev["platform"] == "eos":
        return o["result"][0]["output"] if "result" in o else None
    out = o["ins_api"]["outputs"]["output"]
    out = out[0] if isinstance(out, list) else out
    b = out.get("body")
    return b if isinstance(b, str) else ("" if out.get("code") == "200" else None)


def count(platform, what, text):
    """명령 출력 → 수. 해당 없음(기능 없음 · 오류)은 None"""
    if text is None:
        return None
    if what == "ospf":
        return len(re.findall(r"\bFULL\b", text))
    if what == "evpn":
        if platform == "eos":
            return len(re.findall(r"\bEstab\b", text))
        n = 0
        for line in text.splitlines():                 # NX-OS: 마지막 칸이 숫자(PfxRcd)면 Established
            f = line.split()
            if len(f) >= 10 and re.fullmatch(r"\d+\.\d+\.\d+\.\d+", f[0]) and f[1] == "4":
                n += f[-1].isdigit()
        return n
    if what == "nve":
        if platform == "eos":
            m = re.search(r"Total number of remote VTEPS:\s+(\d+)", text)
            return int(m.group(1)) if m else 0
        return len(re.findall(r"^\s*nve\d+\s+\S+\s+Up\b", text, re.M))
    return None


def snapshot(devices, user, pw, timeout=40):
    """{장비: {ospf, evpn, nve}} — 읽지 못한 값은 None (장비 응답 없음 = 'error')"""
    out = {d["name"]: {} for d in devices}
    with cf.ThreadPoolExecutor(max_workers=48) as ex:
        fut = {ex.submit(_call, d, CMDS[d["platform"]][w], user, pw, timeout): (d, w)
               for d in devices if d["platform"] in CMDS for w in CMDS[d["platform"]]}
        for f in cf.as_completed(fut):
            d, w = fut[f]
            try:
                out[d["name"]][w] = count(d["platform"], w, f.result())
            except Exception:                            # noqa: BLE001 — 응답 없음은 'error' 로 표시만
                out[d["name"]][w] = "error"
    return out


def drops(pre, post):
    """줄어든 것 [(장비, 항목, 전, 후)] — 전에 숫자였는데 후에 더 작거나 응답 없음"""
    res = []
    for n, a in pre.items():
        for w, v in a.items():
            if not isinstance(v, int):
                continue
            after = (post.get(n) or {}).get(w)
            if after == "error" or (isinstance(after, int) and after < v):
                res.append((n, w, v, after))
    return res


def check(devices, pre, user, pw, settle=20, tries=3, sleep=time.sleep):
    """배포 뒤 확인 — settle 초 기다렸다 재고, 줄어든 장비만 tries 번까지 다시 잼"""
    sleep(settle)
    post = snapshot(devices, user, pw)
    for _ in range(tries - 1):
        bad = {n for n, *_ in drops(pre, post)}
        if not bad:
            break
        sleep(settle)
        again = snapshot([d for d in devices if d["name"] in bad], user, pw)
        post.update(again)
    return post, drops(pre, post)


def summary(dr):
    return ", ".join(f"{n} {KO[w]} {a}→{'응답 없음' if b == 'error' else b}" for n, w, a, b in dr)
