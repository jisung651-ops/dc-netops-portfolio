"""시험 장애 만들기 (CENTRAL 에서 실행). 장애마다 백업 → 장애 5분 → 원복 → 백업과 비교 → 8분 쉼.
결과 시각은 campaign.json 에 남겨 채점 정답표로 쓴다. 설정은 저장(write)하지 않는다.
사용: python3 campaign.py <출력폴더> [장애번호 ...]
"""
import json, re, sys, time
from pathlib import Path
import requests, urllib3
urllib3.disable_warnings()

U, P = "admin", "CHANGE_ME"
OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
ONLY = sys.argv[2:]
HOLD, REST = 300, 480
IP = {"B-LF-1": "10.255.2.41", "B-LF-2": "10.255.2.42", "B-LF-3": "10.255.2.43", "B-BL-1": "10.255.2.51", "B-BL-2": "10.255.2.52",
      "A-EVPN-LF-1": "10.255.1.41"}


def eos(dev, cmds, timeout=60):
    r = requests.post(f"https://{IP[dev]}/command-api", auth=(U, P), verify=False, timeout=timeout,
                      json={"jsonrpc": "2.0", "method": "runCmds", "id": 1, "params": {"version": 1, "format": "text", "cmds": ["enable"] + cmds}}).json()
    if "error" in r:
        raise RuntimeError(f"{dev}: {r['error'].get('message')}")
    return [x.get("output", "") for x in r["result"][1:]]


def nx(dev, cmd, kind="cli_show_ascii"):
    b = {"ins_api": {"version": "1.0", "type": kind, "chunk": "0", "sid": "1", "input": cmd, "output_format": "json"}}
    o = requests.post(f"https://{IP[dev]}/ins", json=b, auth=(U, P), verify=False, timeout=90).json()["ins_api"]["outputs"]["output"]
    outs = o if isinstance(o, list) else [o]
    bad = [x for x in outs if str(x.get("code")) != "200"]
    if bad:
        raise RuntimeError(f"{dev}: {bad[0].get('msg')} {bad[0].get('clierror', '')}")
    return outs[-1].get("body", "")


def runcfg(dev):
    t = nx(dev, "show running-config") if dev.startswith("A-") else eos(dev, ["show running-config"])[0]
    return "\n".join(l for l in t.splitlines() if not re.match(r"^(!Time|!Command|! Last|! Command|!Running|\s*$)", l))


FAULTS = {
    "F1": ("B-LF-2", "업링크 Ethernet1 shutdown",
           lambda: eos("B-LF-2", ["configure", "interface Ethernet1", "shutdown", "end"]),
           lambda: eos("B-LF-2", ["configure", "interface Ethernet1", "no shutdown", "end"])),
    "F2": ("B-LF-3", "BGP 이웃 172.16.2.21(B-SP-1) shutdown",
           lambda: eos("B-LF-3", ["configure", "router bgp 65002", "neighbor 172.16.2.21 shutdown", "end"]),
           lambda: eos("B-LF-3", ["configure", "router bgp 65002", "default neighbor 172.16.2.21 shutdown", "end"])),  # no 를 쓰면 EOS 가 "no neighbor … shutdown" 줄을 남김
    "F3": ("B-BL-2", "B-SP-2(172.18.2.16)로 대량 ping 5분",
           lambda: eos("B-BL-2", [f"bash timeout {HOLD + 30} sudo ping -f -s 1400 -W 1 -w {HOLD} 172.18.2.16 | tail -2"], timeout=HOLD + 60),
           lambda: eos("B-BL-2", ["bash timeout 5 pgrep -x ping || true"])),
    "F4": ("A-EVPN-LF-1", "업링크 Ethernet1/1 shutdown",
           lambda: nx("A-EVPN-LF-1", "interface Ethernet1/1 ;shutdown", "cli_conf"),
           lambda: nx("A-EVPN-LF-1", "interface Ethernet1/1 ;no shutdown", "cli_conf")),
    "F5": ("B-BL-1", "interface Vxlan1 shutdown",
           lambda: eos("B-BL-1", ["configure", "interface Vxlan1", "shutdown", "end"]),
           lambda: eos("B-BL-1", ["configure", "interface Vxlan1", "no shutdown", "end"])),
}

log = []
def save():
    (OUT / "campaign.json").write_text(json.dumps(log, ensure_ascii=False, indent=1))

for fid, (dev, what, do, undo) in FAULTS.items():
    if ONLY and fid not in ONLY:
        continue
    rec = {"id": fid, "device": dev, "what": what}
    before = runcfg(dev); (OUT / f"{fid}_{dev}_before.cfg").write_text(before)
    rec["start"] = int(time.time()); print(time.strftime("%H:%M:%S"), fid, dev, what, "시작", flush=True)
    try:
        r = do()
        rec["do_out"] = str(r)[-300:]
        left = HOLD - (time.time() - rec["start"])
        if left > 0:
            time.sleep(left)
    finally:
        rec["end"] = int(time.time())
        rec["undo_out"] = str(undo())[-200:]
        print(time.strftime("%H:%M:%S"), fid, "원복", flush=True)
    time.sleep(20)
    after = runcfg(dev); (OUT / f"{fid}_{dev}_after.cfg").write_text(after)
    rec["same_as_before"] = before == after
    if not rec["same_as_before"]:
        import difflib
        rec["diff"] = "\n".join(list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0))[:40])
    print(time.strftime("%H:%M:%S"), fid, "설정 같음" if rec["same_as_before"] else "설정 다름!", flush=True)
    log.append(rec); save()
    time.sleep(REST)
print("끝", flush=True)
