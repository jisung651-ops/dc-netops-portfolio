"""패브릭 배포 순서. PNET 랩이 원본이다 (상태 파일 없음): 노드는 이름으로 찾는다.

  build    랩 → 노드 → 링크 → 전원
  day0     콘솔로 첫 부팅 처리 · 이름·관리자·기능 (EOS 는 ZTP 끄기·multi-agent 재부팅)
  underlay / overlay / tenant   단계마다 설정 → 저장 → 검증
                                (관리망이 있으면 API 로, API 가 아직 안 뜨면 콘솔로)
  hosts    VPCS 주소 · 게이트웨이 → 호스트끼리 ping
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import api, confdiff, platforms, render, verify
from .pnet import Pnet
from .term import DRIVERS, ConsoleError

STAGES = ("mgmt", "underlay", "overlay", "tenant", "dci")
# PNETLab 은 계정마다 세션이 하나라 두 작업이 동시에 로그인하면 서로 끊는다. 작업이 PNET 에 처음 손댈 때 잡고
# close() 에서 놓는다. API(NX-API · eAPI)만 쓰는 작업(준수 점검 · 백업 · 미리 보기 · 테넌트 적용의 장비 단계)은 잡지 않아
# 다른 패브릭 작업과 동시에 돈다.
PNET_LOCK = threading.Lock()


class pnet_brief:
    """화면에서 잠깐 PNET 을 볼 때 (이미지 목록 · 연결 시험): 작업이 쓰는 중이면 기다리지 않고 PnetBusy"""
    def __enter__(self):
        if not PNET_LOCK.acquire(blocking=False):
            raise PnetBusy("패브릭 작업이 PNETLab 을 쓰는 중 — 끝난 뒤 다시 하세요 (같은 계정으로 로그인하면 작업 세션이 끊김)")
        return self

    def __exit__(self, *a):
        PNET_LOCK.release()


class PnetBusy(ValueError):
    pass


class Run:
    STAGGER = 30        # NX-OSv 켜는 간격 (초)

    def __init__(self, fab, pnet_cfg, log=print):
        self.fab, self.log = fab, log
        self._pn = Pnet(**pnet_cfg)
        self._held = False
        self.drv = {}           # 콘솔 드라이버
        self.apis = {}          # API 클라이언트 (관리망)
        self.no_api = set()     # API 가 끝내 안 떠서 콘솔로 넘긴 장비
        self._lock = threading.Lock()
        self.t0 = time.time()

    def say(self, msg):
        with self._lock:
            self.log(f"{time.strftime('%H:%M:%S')}  {msg}")

    @property
    def pn(self):
        """PNET 클라이언트. 처음 쓸 때 PNET_LOCK 을 잡는다 (다른 작업이 쓰는 중이면 기다림)"""
        if not self._held:
            waited = 0
            while not PNET_LOCK.acquire(timeout=30):
                waited += 30
                if waited == 30 or waited % 300 == 0:
                    self.say(f"다른 패브릭 작업이 PNETLab 을 쓰는 중 — 기다림 ({waited}초)")
                if waited >= 3600:
                    raise RuntimeError("PNETLab 을 1시간 기다렸지만 비지 않음")
            self._held = True
        return self._pn

    # ---- PNET
    def connect(self):
        self.pn.login()
        path = f"/{self.fab.lab}.unl"
        if path not in self.pn.labs():
            raise RuntimeError(f"PNET 에 {path} 가 없음 — 먼저 fabric up")
        self.pn.open(path)
        return path

    def build(self, replace=False):
        fab, pn = self.fab, self.pn
        pn.login()
        path = f"/{fab.lab}.unl"
        if path in pn.labs():
            if not replace:
                raise RuntimeError(f"PNET 에 {path} 가 이미 있음 (--replace 로 지우고 다시)")
            self.say(f"[b0] 옛 랩 {path} 지우기")
            pn.open(path)
            pn.close(destroy=True)
            pn.lab_delete(path)
        avail = set()
        for p in platforms.PLATFORMS.values():
            avail |= set(pn.images(p.template))
        for d in fab.devices:
            if d.image not in avail:
                raise RuntimeError(f"PNET 에 이미지 {d.image} 가 없음 (labkit fabric images 로 확인)")
        self.say(f"[b1] 랩 {path} 만들기")
        pn.lab_create(fab.lab, f"labkit fabric {fab.name}")
        pn.open(path)
        ids = {}
        cols = {"spine": 0, "leaf": 0, "bgw": 0}
        S = len(fab.by_role("spine"))
        for d in fab.devices:
            r = fab.raw.get(d.role) or {}
            x = (200 + cols[d.role] * (360 if d.role == "spine" else 240) if d.role != "bgw"
                 else 200 + S * 360 + cols["bgw"] * 200)          # BGW 는 스파인 줄 오른쪽
            cols[d.role] += 1
            ids[d.name] = pn.node_add(template=d.platform.template, type="qemu", image=d.image, name=d.name,
                                      icon=d.platform.icon, cpu=int(r.get("cpu", d.platform.cpu)),
                                      ram=int(r.get("ram", d.platform.ram)), ethernet=d.ethernet,
                                      left=x, top=360 if d.role == "leaf" else 120)
        for i, h in enumerate(fab.hosts):
            ids[h.name] = pn.node_add(template="vpcs", type="vpcs", name=h.name, icon=platforms.HOST.icon,
                                      ethernet=1, left=160 + i * 120, top=600)
        self.say(f"[b2] 노드 {len(fab.devices)}대 + 호스트 {len(fab.hosts)}대")
        n = 0
        for lf in fab.by_role("leaf") + fab.by_role("bgw"):
            for p in lf.links:
                sp = fab.device(p.peer)
                sp_port = next(q for q in sp.links if q.peer == lf.name)
                pn.link(f"{lf.name}-{sp.name}", ids[lf.name], p.index, ids[sp.name], sp_port.index)
                n += 1
            for p in lf.host_ports:
                pn.link(f"{lf.name}-{p.peer}", ids[lf.name], p.index, ids[p.peer], 0)
                n += 1
        if fab.bgw:            # DCI: 모든 사이트의 BGW 가 같은 PNET 클라우드(브리지)에 붙어 한 구간이 됨
            dnet = pn.cloud("dci", fab.bgw["dci_network"], left=200 + S * 360 + 80, top=20)
            for b in fab.by_role("bgw"):
                pn.attach(ids[b.name], b.dci.index, dnet)
            self.say(f"[b3] DCI (데모): BGW {len(fab.by_role('bgw'))}대 {fab.by_role('bgw')[0].dci.ifname} → PNET 클라우드 {fab.bgw['dci_network']}")
        if fab.mgmt:
            net = pn.cloud("mgmt", fab.mgmt["network"], left=40, top=200)
            for d in fab.devices:
                pn.attach(ids[d.name], 0, net)
            self.say(f"[b3] 관리망: {len(fab.devices)}대 0번 포트 → PNET 클라우드 {fab.mgmt['network']} ({fab.mgmt['net']})")
        self.say(f"[b3] 링크 {n}개")
        # NX-OSv 는 간격을 두고 켠다: 여러 대가 한꺼번에 첫 부팅하면 부하로 스스로 리셋되는 일이 있음 (12/26)
        heavy = [d.name for d in fab.devices if d.platform.name == "nxos"]
        for name, nid in sorted(ids.items(), key=lambda kv: kv[0] in heavy):
            if name in heavy and name != heavy[0]:
                time.sleep(self.STAGGER)
            pn.start(nid)
        self.say("[b4] 모두 켬 — 첫 부팅을 기다림 (NX-OSv 는 수 분)")
        return path

    # ---- 장비 접속
    def driver(self, name, platform, console=False):
        """관리망이 있으면 API, 없거나 응답이 없으면 콘솔. Day-0 · 호스트는 늘 콘솔"""
        if not console and self.fab.mgmt and platform in api.CLIENTS:
            if name in self.apis:
                return self.apis[name]
        if not console and self.fab.mgmt and platform in api.CLIENTS and name not in self.no_api:
            c = api.client(self.fab, self.fab.device(name), log=self.say)
            end, first = time.monotonic() + 300, True   # 재부팅 직후 NX-API 는 수 분 늦게 뜬다 (12/26 leaf-1)
            while time.monotonic() < end:              # 시도 횟수가 아니라 시간으로 (한 번 묻는 데도 시간이 걸림)
                if c.reachable():
                    self.apis[name] = c
                    return c
                if first:
                    self.say(f"{name}: API({c.ip}) 응답 기다림 (최대 5분)")
                    first = False
                time.sleep(min(10, max(0, end - time.monotonic())))
            self.no_api.add(name)                  # 다음 단계부터는 기다리지 않고 바로 콘솔
            self.say(f"{name}: API({c.ip}) 5분 응답 없음 → 콘솔로")
        if name not in self.drv:
            node = self.pn.node_by_name(name)
            if not node:
                raise RuntimeError(f"PNET 랩에 {name} 노드가 없음")
            host, port = self.pn.console(node)
            self.drv[name] = DRIVERS[platform](host, port, self.fab.admin_user, self.fab.admin_password,
                                               log=self.say, name=name)
        return self.drv[name]

    def each(self, items, fn):
        errs = []
        with ThreadPoolExecutor(max_workers=max(1, len(items))) as ex:
            futs = {ex.submit(fn, it): it for it in items}
            for f, it in futs.items():
                try:
                    f.result()
                except Exception as e:          # 장비 하나가 실패해도 나머지 결과는 본다
                    errs.append(f"{getattr(it, 'name', it)}: {e}")
        if errs:
            raise RuntimeError("실패:\n  " + "\n  ".join(errs))

    def close(self):
        for d in self.drv.values():
            d.close()
        self.drv.clear()
        self.apis.clear()
        self.no_api.clear()
        if self._held:
            self._held = False
            PNET_LOCK.release()

    # ---- 단계
    def pick(self, only):
        devs = [d for d in self.fab.devices if not only or d.name in only]
        if only and len(devs) != len(only):
            raise ValueError(f"없는 장비: {set(only) - {d.name for d in devs}}")
        return devs

    def day0(self, only=None):
        fab = self.fab
        self.say("[d0] Day-0 (콘솔): 첫 부팅 처리 → 이름·관리자·기능")

        def one(d):
            t = time.time()
            drv = self.driver(d.name, d.platform.name, console=True)
            if d.platform.name == "nxos":
                # 부하가 크면 첫 부팅이 꼬인다: 리셋 뒤 loader 에서도 못 올라오거나(bootflash), 라인카드가 안 붙어
                # 'system not ready' 가 안 풀림 (12/26). 그때만 노드를 한 번 초기화하고 처음부터 다시.
                # 설정 거부·명령 시간 초과는 초기화해도 같으니 그대로 실패로 둔다.
                for attempt in (1, 2):
                    try:
                        drv.ready(first_boot=True)
                    except ConsoleError as e:
                        if attempt == 2:
                            raise
                        drv = self._rewipe(d, drv, e)
                        continue
                    need_reload = d.role == "leaf" and not drv.arp_tcam_set()   # suppress-arp TCAM 은 재부팅해야 잡힘
                    drv.configure(render.lines(fab, d, "day0"))
                    drv.configure(drv.boot_line(), timeout=900)      # 이미지 검사: 부하 때 2분 넘음
                    try:
                        drv.save()
                        break
                    except ConsoleError as e:
                        if attempt == 2 or "not ready" not in str(e):
                            raise
                        drv = self._rewipe(d, drv, e)
                if need_reload:
                    self.say(f"{d.name}: suppress-arp TCAM 적용을 위해 재부팅")
                    drv.reload()
                    drv.ready(first_boot=False, wake=30)
                drv.wait_modules()
            else:
                drv.ready(first_boot=True)
                if drv.ztp_active():
                    self.say(f"{d.name}: ZTP 끄기 (재부팅)")
                    drv.ztp_cancel()
                    drv.ready(first_boot=True)
                drv.configure(render.lines(fab, d, "day0"))
                drv.save()
                if drv.operating_model() != "multi-agent":
                    self.say(f"{d.name}: multi-agent 라우팅 모델로 재부팅")
                    drv.reload()
                    drv.ready(first_boot=True)
                    if drv.operating_model() != "multi-agent":
                        raise ConsoleError(f"{d.name}: 재부팅 뒤에도 multi-agent 가 아님")
            self.say(f"{d.name}: Day-0 끝 ({time.time() - t:.0f}초)")
        self.each(self.pick(only), one)

    def _rewipe(self, d, drv, why):
        self.say(f"{d.name}: 첫 부팅 실패 → 초기화하고 한 번 더 ({why})")
        drv.close()
        self.drv.pop(d.name, None)
        self.wipe([d.name])
        return self.driver(d.name, d.platform.name, console=True)

    def stage(self, name, only=None):
        fab = self.fab
        if name == "dci" and not fab.by_role("bgw"):
            return                  # 사이트 연결(데모)은 BGW 가 있는 패브릭만
        tag = {"mgmt": "m", "underlay": "u", "overlay": "o", "tenant": "t", "dci": "c"}[name]
        self.say(f"[{tag}1] {name} 설정")

        def push(d):
            ls = render.lines(fab, d, name)
            if not ls:
                return
            drv = self.driver(d.name, d.platform.name)
            drv.ready(first_boot=False)
            if name == "mgmt" and hasattr(drv, "running"):
                # 이미 켜진 feature 를 다시 보내면 NX-OSv 는 grpc 를 재시작해 10분쯤 멈춘다 (12/26) → 없는 줄만
                ls = confdiff.missing(ls, drv.running(), d.platform.name)
                if not ls:
                    self.say(f"{d.name}: 바꿀 것 없음")
                    return
            # NX-OS 의 feature grpc · openconfig 는 켜는 데 수 분 걸린다 (12/26, NX-OSv 에서 2분 넘어 API 가 끊김)
            drv.configure(ls, timeout=900 if name == "mgmt" else 120)
            drv.save()
            self.say(f"{d.name}: {len(ls)}줄 적용·저장")
        self.each(self.pick(only), push)
        self.say(f"[{tag}2] {name} 검증")
        self.check(name)

    def check(self, name):
        fab, results = self.fab, []

        def one(d):
            drv = self.driver(d.name, d.platform.name)
            drv.ready(first_boot=False)
            if name == "underlay":
                ok, det = verify.bgp(fab, drv, d, "bgp")
                items = [("eBGP 이웃", ok, det)]
                if ok and d.vtep_role:
                    ok2, det2 = verify.vtep_ping(fab, drv, d)
                    items.append(("VTEP ping", ok2, det2))
            elif name == "mgmt":
                return              # 관리 기본 설정은 넣은 줄이 곧 확인 (준수 점검에서 봄)
            elif name == "overlay":
                ok, det = verify.bgp(fab, drv, d, "evpn")
                items = [("EVPN 이웃", ok, det)]
            elif name == "dci":
                if d.role != "bgw" or not fab.multisite:
                    return
                # 상대 사이트가 아직 적용 전이면 안 올라오는 게 정상 → 실패로 세지 않고 알리기만
                ok, det = verify.dci(fab, drv, d)
                self.say(f"{d.name}: DCI 이웃 {det} {'✓' if ok else '… 상대 사이트 적용 전이면 정상'}")
                return
            else:
                if not d.vtep_role:
                    return
                ok, det = verify.vteps(fab, drv, d)
                items = [("원격 VTEP", ok, det)]
            for what, ok, det in items:
                self.say(f"{d.name}: {what} {det} {'✓' if ok else '✗'}")
                results.append(ok)
                if not ok:
                    raise RuntimeError(f"{what} {det}")
        self.each(fab.devices, one)
        return all(results)

    def hosts(self):
        fab = self.fab
        self.say("[h1] 호스트 주소 · 게이트웨이 ping")

        def one(h):
            drv = self.driver(h.name, "vpcs", console=True)
            drv.ready()
            drv.set_ip(h.ip, h.gateway)
            for _ in range(6):                         # ARP·MAC 학습 (조용한 호스트는 광고되지 않음)
                ok, _ = drv.ping(h.gateway, 2)
                if ok:
                    break
                time.sleep(5)
            self.say(f"{h.name}: {h.ip} gw {h.gateway} {'✓' if ok else '✗'}")
            if not ok:
                raise RuntimeError("게이트웨이 응답 없음")
        self.each(fab.hosts, one)
        self.say("[h2] 호스트끼리 ping (다른 리프)")
        bad = []
        for kind, a, b in verify.host_pairs(fab):
            drv = self.driver(a.name, "vpcs", console=True)
            if kind == "격리":                         # 다른 테넌트(VRF): 응답이 없어야 정상
                ok, _ = drv.ping(b.ip.split("/")[0], 3)
                self.say(f"{a.name}({a.tenant}) → {b.name}({b.tenant})  격리  {ok}/3 {'✗ 새어 나감' if ok else '✓ 막힘'}")
                if ok:
                    bad.append(f"{a.name}→{b.name} 격리 안 됨")
                continue
            for _ in range(6):
                ok, out = drv.ping(b.ip.split("/")[0], 3)
                if ok:
                    break
                time.sleep(5)
            self.say(f"{a.name}({a.leaf}, VLAN {a.vlan}) → {b.name}({b.leaf}, VLAN {b.vlan})  {kind}  "
                     f"{ok}/3 {'✓' if ok else '✗'}")
            if not ok:
                bad.append(f"{a.name}→{b.name}")
        if bad:
            raise RuntimeError("호스트 ping 실패: " + ", ".join(bad))

    def up(self, replace=False):
        self.build(replace)
        self.day0()
        for st in STAGES:
            self.stage(st)
        self.hosts()
        self.say(f"끝 — {time.time() - self.t0:.0f}초")

    def push(self):
        """이미 있는 랩에 Day-0 뒤 단계만 다시 넣는다 (중간 실패 뒤 이어 하기, 손으로 바뀐 설정 되돌리기)"""
        self.connect()
        for st in STAGES:
            self.stage(st)
        self.hosts()
        self.say(f"끝 — {time.time() - self.t0:.0f}초")

    def wipe(self, names):
        """장비를 처음 상태로 (끄기 → 디스크 지우기 → 켜기). 첫 부팅이 꼬였을 때"""
        for n in names:
            node = self.pn.node_by_name(n)
            if not node:
                raise ValueError(f"없는 장비: {n}")
            self.pn.stop(int(node["id"]))
            self.pn._req("POST", "/api/labs/session/nodes/wipe", {"id": int(node["id"])})
            self.pn.start(int(node["id"]))
            self.say(f"{n}: 지우고 다시 켬")

    def down(self):
        self.pn.login()
        path = f"/{self.fab.lab}.unl"
        if path not in self.pn.labs():
            self.say(f"{path} 없음")
            return
        self.pn.open(path)
        self.pn.close(destroy=True)
        self.pn.lab_delete(path)
        self.say(f"{path} 지움 (노드 정지·삭제)")
