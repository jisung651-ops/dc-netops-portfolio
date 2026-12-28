"""기술 지원 묶음 (Nexus Dashboard 의 Log Collector · tech-support 처럼): 장애를 넘길 때 한 파일로.

  collect(run, fab)   장비마다 show 명령 결과 + 컨트롤러 쪽 기록(의도 · 변경 이력 · 요청 · 준수 · 엔드포인트 · 최근 스냅숏 · syslog)
                      → <STATE>/<패브릭>/techsupport/<시각>.tar.gz
암호는 묶기 전에 가린다 (의도의 관리자 암호, 설정의 password · secret 줄).
"""
import io
import json
import re
import tarfile
import time

from . import endpoints, policy, snapshot

CMDS = {
    "nxos": ["show version", "show module", "show running-config", "show interface brief", "show ip interface brief vrf all",
             "show bgp ipv4 unicast summary", "show bgp l2vpn evpn summary", "show nve peers", "show nve vni",
             "show ip route vrf all", "show mac address-table", "show ip arp vrf all", "show system resources",
             "show logging last 300", "show hardware access-list tcam region", "show feature"],
    "eos": ["show version", "show running-config", "show interfaces status", "show ip interface brief vrf all",
            "show ip bgp summary", "show bgp evpn summary", "show vxlan vtep", "show vxlan vni",
            "show ip route vrf all", "show mac address-table", "show ip arp vrf all", "show processes top once",
            "show logging last 300", "show management api gnmi"],
}
SECRET = re.compile(r"^(\s*(?:snmp-server (?:community|user \S+)|username|enable|.*?(?:password|secret|key)))\s+.*$", re.I | re.M)


def mask(text, fab):
    text = SECRET.sub(r"\1 ********", text)
    return text.replace(fab.admin_password, "********") if fab.admin_password else text


def _add(tar, path, data):
    b = data.encode() if isinstance(data, str) else data
    ti = tarfile.TarInfo(path)
    ti.size, ti.mtime = len(b), int(time.time())
    tar.addfile(ti, io.BytesIO(b))


def collect(run, fab, logs=(), say=None):
    say = say or (lambda m: None)
    ts = time.strftime("%Y%m%d-%H%M%S")
    d = policy.state_dir(fab.name) / "techsupport"
    d.mkdir(parents=True, exist_ok=True)
    out = {}

    def one(dev):
        drv = run.driver(dev.name, dev.platform.name)
        parts = []
        for c in CMDS[dev.platform.name]:
            try:
                parts.append(f"===== {c}\n{drv.show(c, 120)}")
            except Exception as e:
                parts.append(f"===== {c}\n(실패: {str(e)[:200]})")
        out[dev.name] = mask("\n\n".join(parts), fab)
        say(f"{dev.name}: 명령 {len(CMDS[dev.platform.name])}개")
    run.each(fab.devices, one)
    p = d / f"{ts}.tar.gz"
    root = f"labkit-techsupport-{fab.name}-{ts}"
    with tarfile.open(p, "w:gz") as tar:
        for dn, text in sorted(out.items()):
            _add(tar, f"{root}/devices/{dn}.txt", text)
        intent = json.dumps({k: v for k, v in fab.raw.items() if k not in ("pnet",)}, ensure_ascii=False, indent=1, default=str)
        _add(tar, f"{root}/controller/intent.json", mask(intent, fab))
        _add(tar, f"{root}/controller/history.json", json.dumps(policy.history(fab.name, 500), ensure_ascii=False, indent=1))
        _add(tar, f"{root}/controller/requests.json", json.dumps(policy.requests(fab.name, 100), ensure_ascii=False, indent=1))
        _add(tar, f"{root}/controller/endpoints.json", json.dumps(endpoints.view(fab.name), ensure_ascii=False, indent=1))
        _add(tar, f"{root}/controller/endpoint_moves.json", json.dumps(endpoints.moves(fab.name, 500), ensure_ascii=False, indent=1))
        ss = snapshot.snapshots(fab.name, 1)
        if ss:
            _add(tar, f"{root}/controller/snapshot-latest.json", json.dumps(snapshot.load(fab.name, ss[0]["id"]), ensure_ascii=False, indent=1))
        _add(tar, f"{root}/controller/syslog.jsonl", "\n".join(json.dumps(x, ensure_ascii=False) for x in logs))
        _add(tar, f"{root}/README.txt", f"labkit 기술 지원 묶음\n패브릭 {fab.name} · {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
             f"devices/   장비별 show 명령 결과 (암호 가림)\ncontroller/ 의도 · 변경 이력 · 요청 · 엔드포인트 · 최근 스냅숏 · syslog\n")
    return {"file": p.name, "size": p.stat().st_size, "devices": sorted(out)}


def bundles(name):
    d = policy.state_dir(name) / "techsupport"
    if not d.exists():
        return []
    return [{"file": p.name, "size": p.stat().st_size, "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime))}
            for p in sorted(d.glob("*.tar.gz"), reverse=True)]


def path_of(name, f):
    if not re.match(r"^[0-9]{8}-[0-9]{6}\.tar\.gz$", f or ""):
        raise ValueError("파일 이름 형식이 아님")
    p = policy.state_dir(name) / "techsupport" / f
    if not p.exists():
        raise ValueError("없음")
    return p
