"""labkit 명령줄.

  labkit status                         ESXi·데이터스토어·풀·노드 요약
  labkit role list                      역할 카탈로그
  labkit node list                      노드 목록 (ESXi 주석 기준)
  labkit node create NAME -r ROLE [--ip A.B.C.D] [--cpu N] [--mem MB] [--disk GB] [--dry-run]
  labkit node rm NAME [-y]
  labkit node ssh NAME [명령...]
  labkit image import VMDK NAME         빌드한 이미지를 데이터스토어로
  labkit controller deploy NAME --ip A  컨트롤러 장비 만들기 (인터넷 되는 호스트에서, LABKIT_WEB_PASS 필요)
  labkit controller install IP          설치만 다시
  labkit controller upgrade IP          설정은 두고 엔진·포털만 새로
  labkit controller sync IP [앱...]      앱 이미지를 컨트롤러 저장소로 (인터넷 되는 호스트에서)
  labkit appliance build NAME --ip A --image VMDK [--app X]   배포용 컨트롤러 VM 만들고 봉인
  labkit appliance export NAME --out DIR [--version V]        그 VM 을 OVA 하나로
  labkit fabric images|plan|up|stage|verify|check|backup|tenants|down -f fabric.yml
                                                PNETLab 에 EVPN/VXLAN 패브릭 · 테넌트 정책 · 준수 점검 (labkit.yml 필요 없음)
"""
import argparse
import json
import os
import sys

from . import __version__, catalog, config, nodes
from .esxi import Esxi, EsxiError


def table(rows, cols):
    if not rows:
        print("  (없음)")
        return
    w = {c: max(len(c), *(len(str(r.get(c, "") if r.get(c) is not None else "-")) for r in rows)) for c in cols}
    print("  " + "  ".join(c.upper().ljust(w[c]) for c in cols))
    for r in rows:
        print("  " + "  ".join(str(r.get(c) if r.get(c) is not None else "-").ljust(w[c]) for c in cols))


def cmd_status(cfg, a):
    esx = Esxi(cfg)
    ns = nodes.listing(cfg, esx)
    used = {n["ip"] for n in ns} & set(cfg.pool)
    print(f"ESXi       {cfg.esxi_host}  {esx.about()}")
    print(f"데이터스토어 {cfg.datastore}  남은 용량 {esx.datastore_free() / 2**30:.0f} GiB")
    print(f"포트 그룹   {cfg.network}")
    print(f"IP 풀      {cfg.pool[0]} ~ {cfg.pool[-1]}  ({len(cfg.pool) - len(used)}/{len(cfg.pool)} 남음)")
    print("이미지      " + ", ".join(cfg.images) + f"  (기본 {cfg.default_image})")
    print(f"노드       {len(ns)} 대 (켜짐 {sum(n['power'] == 'poweredOn' for n in ns)})")


def cmd_role_list(cfg, a):
    rows = [{"role": r["name"], "cpu": r["size"]["cpu"], "mem": r["size"]["mem"], "disk": r["size"]["disk"],
             "summary": r.get("summary", "")} for r in catalog.roles(cfg).values()]
    table(rows, ["role", "cpu", "mem", "disk", "summary"])


def cmd_node_list(cfg, a):
    rows = nodes.listing(cfg)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return
    for r in rows:
        r["power"] = {"poweredOn": "on", "poweredOff": "off"}.get(r["power"], r["power"])
        r["apps"] = ",".join(r["apps"]) or "-"
    table(rows, ["name", "role", "ip", "power", "cpu", "mem", "disk", "apps", "created"])


def cmd_node_create(cfg, a):
    esx = Esxi(cfg, dry=a.dry_run)
    p = nodes.plan(cfg, a.name, a.role, ip=a.ip, cpu=a.cpu, mem=a.mem, disk=a.disk, image=a.image,
                   apps=a.app or [], esx=None if a.dry_run else esx, check_arp=not a.no_arp)
    print(f"{p['name']}: 역할 {p['role']}, IP {p['ip']} (MAC {p['mac']}), "
          f"{p['cpu']} vCPU / {p['mem']} MB / {p['disk']} GB, 이미지 {p['image']}")
    if a.show_userdata:
        print(p["_userdata"])
    r = nodes.create(cfg, p, esx=esx, wait=not a.no_wait)
    if r.get("ready") or esx.dry or a.no_wait:
        print(f"{'준비 끝' if r['ok'] else '확인 실패'} — {r['seconds']} 초" +
              (f", ssh {cfg.ssh_user}@{p['ip']}" if r["ok"] else f"\n  점검: {r.get('check')}\n  {r.get('detail')}"))
    else:
        print(f"확인 실패 — {r.get('detail')}")
    return 0 if r["ok"] else 1


def cmd_node_rm(cfg, a):
    if not a.yes:
        if input(f"{a.name} 을 지웁니다 (디스크 포함). 계속? [y/N] ").lower() != "y":
            return 1
    nodes.delete(cfg, a.name)
    print(f"{a.name} 지움")


def cmd_node_ssh(cfg, a):
    rows = {r["name"]: r for r in nodes.listing(cfg)}
    if a.name not in rows:
        raise SystemExit(f"{a.name} 없음")
    ip = rows[a.name]["ip"]
    cmd = ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR"]
    if cfg.ssh_private_key:
        cmd += ["-i", cfg.ssh_private_key]
    os.execvp("ssh", cmd + [f"{cfg.ssh_user}@{ip}", *a.command])


def cmd_image_import(cfg, a):
    path = Esxi(cfg).image_import(a.vmdk, a.name)
    print(f"가져옴: [{cfg.datastore}] {path}\nlabkit.yml images 에 '{a.name}: {path}' 를 넣으세요")


def cmd_controller_deploy(cfg, a):
    from . import controller
    web_pw = os.environ.get("LABKIT_WEB_PASS")
    if not web_pw:
        raise ValueError("LABKIT_WEB_PASS 에 포털 암호를 넣으세요")
    esx = Esxi(cfg)
    p = nodes.plan(cfg, a.name, "controller", ip=a.ip, cpu=a.cpu, mem=a.mem, disk=a.disk, esx=esx,
                   outside_pool=True)
    print(f"컨트롤러 {p['name']}: {p['ip']}, {p['cpu']} vCPU / {p['mem']} MB / {p['disk']} GB")
    r = nodes.create(cfg, p, esx=esx)
    if not r.get("ok"):
        print(f"노드 준비 실패 — {r.get('detail')}")
        return 1
    print(f"노드 준비 끝 — {r['seconds']} 초. 컨트롤러 설치")
    c = controller.install(cfg, p["ip"], cfg.esxi_password, web_pw)
    print(f"포털: {c['portal']}  (컨트롤러 키: {c['controller_key'][:40]}…)")
    if a.sync:
        controller.sync_apps(cfg, p["ip"])
    return 0


def cmd_controller_install(cfg, a):
    from . import controller
    web_pw = os.environ.get("LABKIT_WEB_PASS")
    if not web_pw:
        raise ValueError("LABKIT_WEB_PASS 에 포털 암호를 넣으세요")
    c = controller.install(cfg, a.ip, cfg.esxi_password, web_pw)
    print(f"포털: {c['portal']}")


def cmd_controller_upgrade(cfg, a):
    from . import controller
    controller.upgrade(cfg, a.ip)
    print(f"업그레이드 끝: https://{a.ip}/")


def cmd_controller_sync(cfg, a):
    from . import controller
    imgs = controller.sync_apps(cfg, a.ip, a.apps or None)
    print(f"이미지 {len(imgs)}개를 {a.ip}:5000 으로 옮김")


def cmd_appliance_build(cfg, a):
    from . import appliance
    appliance.build(cfg, a.name, a.ip, a.image, apps=a.app or None)


def cmd_appliance_export(cfg, a):
    from . import appliance
    appliance.export(cfg, a.name, a.out, version=a.version, reuse=a.reuse)


def _fabric(a):
    from .fabric import model
    return model.load(a.file)


def cmd_fabric_images(cfg, a):
    from .fabric import model, platforms
    from .fabric.pnet import Pnet
    fab = model.load(a.file)
    pn = Pnet(**model.pnet_settings(fab))
    pn.login()
    avail = set()
    for p in platforms.PLATFORMS.values():
        avail |= set(pn.images(p.template))
    rows, missing = platforms.catalog(avail)
    mark = {"verified": "✓ 검증됨", "untested": "△ 미검증", "unsupported": "✗"}
    table([{**r, "spine": mark[r["spine"]], "leaf": mark[r["leaf"]]} for r in rows],
          ["image", "platform", "spine", "leaf"])
    if missing:
        print("  PNET 에 없는 검증 대상 이미지: " + ", ".join(missing))
    for d in fab.devices[:1] + fab.by_role("leaf")[:1]:
        st = platforms.status(d.image, d.role) if d.image in avail else "없음"
        print(f"  이 파일의 {d.role}: {d.image} → {mark.get(st, st)}")


def cmd_fabric_plan(cfg, a):
    from .fabric import model, render
    fab = model.load(a.file)
    print(model.summary(fab))
    if a.out:
        for p in render.write_all(fab, a.out):
            print(f"  설정 → {p}")


def _run(a):
    from .fabric import deploy, model
    fab = model.load(a.file)
    return deploy.Run(fab, model.pnet_settings(fab))


def cmd_fabric_up(cfg, a):
    r = _run(a)
    try:
        r.up(replace=a.replace)
    finally:
        r.close()


def cmd_fabric_stage(cfg, a):
    r = _run(a)
    try:
        r.connect()
        only = [x for x in (a.only or "").split(",") if x]
        if a.wipe:
            r.wipe(only or [d.name for d in r.fab.devices])
        if a.name == "day0":
            r.day0(only)
        elif a.name == "hosts":
            r.hosts()
        else:
            r.stage(a.name, only)
    finally:
        r.close()


def cmd_fabric_verify(cfg, a):
    r = _run(a)
    try:
        r.connect()
        for st in ("underlay", "overlay", "tenant"):
            r.say(f"[v] {st}")
            r.check(st)
        r.hosts()
    finally:
        r.close()


def cmd_fabric_check(cfg, a):
    from .fabric import policy
    r = _run(a)
    try:
        res = policy.check(r, r.fab)
    finally:
        r.close()
    for dn, x in res["devices"].items():
        miss = {k: len(v) for k, v in x["stages"].items() if v}
        print(f"  {dn:<9} {'준수' if x['ok'] else '차이'}  "
              + " ".join(f"{k} −{n}" for k, n in miss.items()) + (f"  의도에 없음: {', '.join(x['extra'])}" if x["extra"] else ""))
        if a.verbose:
            for k, v in x["stages"].items():
                for line in v:
                    print(f"      [{k}] {line}")
    return 0 if res["ok"] else 2


def cmd_fabric_backup(cfg, a):
    from .fabric import policy
    r = _run(a)
    try:
        bid = policy.backup(r, r.fab)
        policy.log_change(r.fab.name, {"action": "backup", "result": "done", "backup": bid, "who": "cli"})
    finally:
        r.close()
    print(f"백업 → {policy.state_dir(r.fab.name) / 'backups' / bid}")


def cmd_fabric_tenants(cfg, a):
    """-f 의 테넌트를 장비에 맞춤. --from 은 지금 장비에 들어간 의도 파일 (빠진 테넌트·VLAN 을 지우려면 필요)"""
    from .fabric import model, policy
    r = _run(a)
    old = model.load(a.from_file) if a.from_file else r.fab
    try:
        if a.apply:
            e = policy.apply(r, old, r.fab, who="cli", hosts=not a.no_hosts)
            print(f"끝 — 백업 {e['backup']}, {e['seconds']}초")
            return 0
        pv = policy.preview(r, old, r.fab)
    finally:
        r.close()
    for line in pv["changes"] or ["바뀐 테넌트 없음 (장비 차이만 맞춤)"]:
        print(f"  {line}")
    for dn, x in pv["devices"].items():
        print(f"\n  {dn}  지울 줄 {len(x['delete'])} · 넣을 줄 {len(x['add'])} ({x['via']})")
        for line in x["delete"]:
            print(f"    - {line}")
        for line in x["add"]:
            print(f"    + {line}")
    print("\n  적용하려면 --apply")


def cmd_fabric_down(cfg, a):
    if not a.yes and input(f"PNET 랩 labkit-{_fabric(a).name} 을 노드째 지울까요? [y/N] ").strip().lower() != "y":
        return 1
    _run(a).down()


def cmd_release(cfg, a):
    """포털 '설정 → 업그레이드' 에 올릴 꾸러미: 엔진 · 포털 · 역할 + release.json (버전 · 파일 해시) + 서명"""
    import tempfile
    from pathlib import Path
    from . import controller, system
    if a.keygen:
        k = system.release_keygen()
        print(f"서명 키: {k} (빌드하는 곳에만 두기) · 공개 키: {k}.pub (컨트롤러 설치 · OVA 빌드 때 /etc/labkit/release-keys 로 들어감)")
        return
    data = system.release_make(controller._src_tar(), __version__)
    with tempfile.TemporaryDirectory() as d:            # 만든 쪽 공개 키로 바로 검사
        trust = Path(d) / "trust"
        trust.write_text(system.trust_line(Path(str(system.release_key()) + ".pub").read_text()))
        info = system.release_inspect(data, trust=trust)
    out = Path(a.out or f"dist/labkit-{__version__}.tar.gz")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    print(f"{out}  labkit {info['version']} · {info['files']}개 항목 · {len(data) // 1024} KB · 서명됨 · sha256 {info['sha256'][:16]}…")


def parser():
    ap = argparse.ArgumentParser(prog="labkit", description="ESXi 위에 역할별 실습 노드를 바로 찍어내는 도구")
    ap.add_argument("-c", "--config", help="labkit.yml 경로")
    ap.add_argument("-V", "--version", action="version", version=f"labkit {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    x = sub.add_parser("release", help="포털 업그레이드용 꾸러미 만들기")
    x.add_argument("-o", "--out", help="출력 파일 (기본 dist/labkit-<버전>.tar.gz)")
    x.add_argument("--keygen", action="store_true", help="서명 키 만들기 (~/.config/labkit/release_ed25519)")
    x.set_defaults(fn=cmd_release)

    r = sub.add_parser("role").add_subparsers(dest="sub", required=True)
    r.add_parser("list").set_defaults(fn=cmd_role_list)

    n = sub.add_parser("node").add_subparsers(dest="sub", required=True)
    x = n.add_parser("list")
    x.add_argument("--json", action="store_true")
    x.set_defaults(fn=cmd_node_list)
    x = n.add_parser("create")
    x.add_argument("name")
    x.add_argument("-r", "--role", required=True)
    x.add_argument("--ip")
    x.add_argument("--cpu", type=int)
    x.add_argument("--mem", type=int, help="MB")
    x.add_argument("--disk", type=int, help="GB (이미지보다 크면 첫 부팅에 늘림)")
    x.add_argument("--image")
    x.add_argument("--app", action="append", help="첫 부팅에 켤 앱 (여러 번)")
    x.add_argument("--dry-run", action="store_true", help="계산·govc 명령만 보여 줌")
    x.add_argument("--no-wait", action="store_true")
    x.add_argument("--no-arp", action="store_true", help="ARP 확인 생략 (다른 L2 에서 실행할 때)")
    x.add_argument("--show-userdata", action="store_true")
    x.set_defaults(fn=cmd_node_create)
    x = n.add_parser("rm")
    x.add_argument("name")
    x.add_argument("-y", "--yes", action="store_true")
    x.set_defaults(fn=cmd_node_rm)
    x = n.add_parser("ssh")
    x.add_argument("name")
    x.add_argument("command", nargs="*")
    x.set_defaults(fn=cmd_node_ssh)

    i = sub.add_parser("image").add_subparsers(dest="sub", required=True)
    x = i.add_parser("import")
    x.add_argument("vmdk")
    x.add_argument("name")
    x.set_defaults(fn=cmd_image_import)
    c = sub.add_parser("controller").add_subparsers(dest="sub", required=True)
    x = c.add_parser("deploy")
    x.add_argument("name")
    x.add_argument("--ip", required=True)
    x.add_argument("--cpu", type=int)
    x.add_argument("--mem", type=int)
    x.add_argument("--disk", type=int)
    x.add_argument("--sync", action="store_true", help="설치 뒤 앱 이미지도 옮김")
    x.set_defaults(fn=cmd_controller_deploy)
    x = c.add_parser("install", help="이미 있는 노드에 컨트롤러 설치만 (다시)")
    x.add_argument("ip")
    x.set_defaults(fn=cmd_controller_install)
    x = c.add_parser("upgrade", help="설정은 두고 엔진·포털만 새로")
    x.add_argument("ip")
    x.set_defaults(fn=cmd_controller_upgrade)
    x = c.add_parser("sync")
    x.add_argument("ip")
    x.add_argument("apps", nargs="*")
    x.set_defaults(fn=cmd_controller_sync)
    p = sub.add_parser("appliance", help="배포용 컨트롤러 OVA").add_subparsers(dest="sub", required=True)
    x = p.add_parser("build", help="빌드 노드 → 컨트롤러·앱 이미지·노드 이미지 → 봉인·전원 끔")
    x.add_argument("name")
    x.add_argument("--ip", required=True)
    x.add_argument("--image", action="append", required=True, help="OVA 에 넣을 노드 이미지 vmdk (여러 번)")
    x.add_argument("--app", action="append", help="내장 저장소에 넣을 앱 (기본: 카탈로그 전부)")
    x.set_defaults(fn=cmd_appliance_build)
    x = p.add_parser("export", help="봉인된 빌드 VM → OVA")
    x.add_argument("name")
    x.add_argument("--out", required=True)
    x.add_argument("--version")
    x.add_argument("--reuse", action="store_true", help="이미 받아 둔 내보내기로 OVF 정리·묶기만 다시")
    x.set_defaults(fn=cmd_appliance_export)
    f = sub.add_parser("fabric", help="PNETLab 에 EVPN/VXLAN 패브릭").add_subparsers(dest="sub", required=True)
    for name, fn, hlp in (("images", cmd_fabric_images, "PNET 이미지 → 호환 표"),
                          ("plan", cmd_fabric_plan, "주소·링크·설정 미리보기 (PNET 안 씀)"),
                          ("up", cmd_fabric_up, "랩 → Day-0 → 언더레이 → 오버레이 → 테넌트 → 호스트"),
                          ("stage", cmd_fabric_stage, "단계 하나만 다시"),
                          ("verify", cmd_fabric_verify, "검증만"),
                          ("check", cmd_fabric_check, "준수 점검: 의도 줄이 장비에 다 있는지 (관리망 API)"),
                          ("backup", cmd_fabric_backup, "모든 장비 running-config 백업"),
                          ("tenants", cmd_fabric_tenants, "테넌트 정책: 미리 보기 (--apply 로 적용)"),
                          ("down", cmd_fabric_down, "랩 지우기")):
        x = f.add_parser(name, help=hlp)
        x.add_argument("-f", "--file", default="fabric.yml")
        if name == "plan":
            x.add_argument("--out", help="장비별 설정 파일을 쓸 폴더")
        if name == "up":
            x.add_argument("--replace", action="store_true", help="같은 이름 랩이 있으면 지우고 다시")
        if name == "check":
            x.add_argument("-v", "--verbose", action="store_true", help="빠진 줄까지")
        if name == "tenants":
            x.add_argument("--from", dest="from_file", help="지금 장비에 들어간 의도 파일 (회수 계산용)")
            x.add_argument("--apply", action="store_true")
            x.add_argument("--no-hosts", action="store_true", help="호스트 주소 다시 넣기·ping 생략")
        if name == "stage":
            x.add_argument("name", choices=["day0", "mgmt", "underlay", "overlay", "tenant", "hosts"])
            x.add_argument("--only", help="장비 이름 (쉼표로 여럿)")
            x.add_argument("--wipe", action="store_true", help="먼저 장비를 처음 상태로 (첫 부팅이 꼬였을 때)")
        if name == "down":
            x.add_argument("-y", "--yes", action="store_true")
        x.set_defaults(fn=fn)
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    cfg = None if a.cmd in ("fabric", "release") else config.load(a.config)
    try:
        return a.fn(cfg, a) or 0
    except (EsxiError, ValueError, RuntimeError, catalog.CatalogError, KeyError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
