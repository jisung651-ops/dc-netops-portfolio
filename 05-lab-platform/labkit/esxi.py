"""ESXi 다루기 (govc). labkit 이 만든 VM(주석이 'labkit:' 로 시작)만 바꾸거나 지운다."""
import json
import shutil
import subprocess
import time

TAG = "labkit:"
PREFIX = "lk-"
BASE_DISK_GB = 25          # 골든 이미지 디스크 크기. 더 달라면 그만큼 thin 데이터 디스크를 붙인다


class EsxiError(RuntimeError):
    pass


def friendly(err, host=""):
    """govc 오류 원문(SOAP JSON · Go 네트워크 오류)을 처음 쓰는 사람이 알아듣는 말로. 12/29 새 배포 시험에서
    ESXi 암호를 틀리면 SOAP 응답 전체가 마법사에 그대로 나왔다"""
    import re
    s = str(err)
    low = s.lower()
    where = f" ({host})" if host else ""
    if "incorrect user name or password" in low or "invalidlogin" in low:
        return f"ESXi 로그인 실패{where}: 계정 또는 암호가 틀렸습니다"
    if any(k in low for k in ("no route to host", "i/o timeout", "connection refused", "network is unreachable",
                              "no such host", "connection timed out", "context deadline exceeded")):
        return (f"ESXi 에 닿지 않습니다{where}. 주소가 맞는지, 이 컨트롤러에서 ESXi 443 으로 갈 수 있는지(같은 망 · 방화벽) "
                f"확인하세요")
    if "certificate" in low or "x509" in low:
        return f"ESXi 인증서 오류{where}: {s[-160:]}"
    m = re.search(r'"String":\s*"([^"]+)"', s)          # SOAP 오류면 사람이 읽는 문장만
    if m:
        return f"ESXi 오류{where}: {m.group(1)}"
    return s if len(s) <= 300 else s[:300] + " …"


class Esxi:
    def __init__(self, cfg, dry=False):
        self.cfg, self.dry = cfg, dry
        self.govc = shutil.which("govc")
        if not self.govc and not dry:
            raise EsxiError("govc 가 없음 (https://github.com/vmware/govmomi/releases)")
        if not cfg.esxi_password and not dry:
            raise EsxiError("ESXi 암호 환경 변수가 비어 있음 (labkit.yml esxi.password_env)")

    # ---- 기본
    def run(self, *args, json_out=False, check=True, quiet=False):
        cmd = [self.govc or "govc", *args]
        if self.dry:
            print("  [dry] " + " ".join(a if len(a) < 120 else a[:117] + "..." for a in cmd))
            return {} if json_out else ""
        env = {**__import__("os").environ, **self.cfg.govc_env}
        p = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if check and p.returncode:
            raise EsxiError(f"govc {args[0]}: {p.stderr.strip() or p.stdout.strip()}")
        out = p.stdout
        return (json.loads(out) if out.strip() else {}) if json_out else out

    def about(self):
        d = self.run("about", "-json", json_out=True)
        a = d.get("about") or d.get("About") or {}
        return a.get("fullName") or a.get("FullName") or "?"

    def maintenance(self):
        """유지보수 모드면 가져오기 · 켜기가 vim.fault.InvalidState 로만 실패한다 (12/27 중첩 ESXi) — 미리 묻는다"""
        d = self.run("host.info", "-json", json_out=True, check=False)
        g = lambda o, k: (o or {}).get(k) or (o or {}).get(k[0].upper() + k[1:])
        hs = g(d, "hostSystems") or []
        return bool(hs and g(g(hs[0], "runtime"), "inMaintenanceMode"))

    def datastore_free(self):
        d = self.run("datastore.info", "-json", self.cfg.datastore, json_out=True)
        ds = (d.get("datastores") or d.get("Datastores") or [{}])[0]
        s = ds.get("summary") or ds.get("Summary") or {}
        return int(s.get("freeSpace") or s.get("FreeSpace") or 0)

    # ---- 첫 설정 마법사용 조회
    def datastores(self):
        d = self.run("datastore.info", "-json", "*", json_out=True)
        out = []
        for ds in d.get("datastores") or d.get("Datastores") or []:
            s = ds.get("summary") or ds.get("Summary") or {}
            out.append({"name": s.get("name") or ds.get("name"),
                        "free_gib": round(int(s.get("freeSpace") or 0) / 2**30),
                        "cap_gib": round(int(s.get("capacity") or 0) / 2**30)})
        return sorted(out, key=lambda x: -x["free_gib"])

    def networks(self):
        paths = self.run("find", "/", "-type", "n").splitlines()
        return sorted({p.rsplit("/", 1)[-1] for p in paths if p.strip()})

    def portgroup_of(self, ip=None, macs=()):
        """컨트롤러 자신이 붙은 포트 그룹 (첫 설정의 기본값).
        MAC 으로 먼저 찾는다: 콘솔에서 IP 를 막 바꾸면 VMware Tools 가 새 IP 를 늦게 알린다."""
        macs = {m.lower() for m in macs}
        vms = self.vms()
        for v in vms:
            for mac, pg in v["nics"]:
                if mac in macs and pg:
                    return pg
        for v in vms:
            if ip and v["guest_ip"] == ip and v["nics"]:
                return v["nics"][0][1]
        return None

    def _image_files(self, name):
        """images 폴더에서 이 이미지에 딸린 파일 이름 (name.vmdk · name-flat.vmdk · name.ok · 가져오다 남은 name.vmx …)"""
        p = subprocess.run([self.govc, "datastore.ls", "-ds", self.cfg.datastore, f"{self.cfg.folder}/images/"],
                           env={**__import__("os").environ, **self.cfg.govc_env}, capture_output=True, text=True)
        if p.returncode:
            return []
        return [f.strip() for f in p.stdout.splitlines() if f.strip().startswith((f"{name}.", f"{name}-"))]

    def image_state(self, name):
        """missing · ok · partial. ok 는 가져오기가 끝까지 간 표시(name.ok)가 있을 때만.
        12/29: 가져오는 중에 컨트롤러가 꺼지면 반쪽 vmdk 가 남고, 다시 적용하면 그걸 '이미 있음'으로 써서 노드가 부팅 중 깨졌다"""
        files = self._image_files(name)
        if f"{name}.vmdk" not in files:
            return "partial" if files else "missing"
        return "ok" if f"{name}.ok" in files else "partial"

    def image_exists(self, name):
        return self.image_state(name) == "ok"

    def image_clear(self, name):
        """반쪽 이미지 지우기. 이 폴더의 노드가 하나라도 있으면 (부모 디스크일 수 있음) 지우지 않고 멈춘다"""
        users = [v["vm"] for v in self.nodes() if (v["labkit"] or {}).get("image") == name]
        if users:
            raise EsxiError(f"{self.cfg.folder}/images/{name} 이 끝까지 가져와지지 않았는데, 이 폴더의 노드({', '.join(users)})가 있어 "
                            f"지우지 않음 — 첫 설정에서 다른 폴더 이름을 쓰세요")
        folder = f"{self.cfg.folder}/images"
        # import.vmdk 는 이미지 이름으로 임시 VM 을 등록해 두고 끝나면 지운다. 도중에 꺼지면 등록이 남아
        # 다시 가져올 때 "identifier … already exists" 로 실패한다 (12/29). 경로가 이 images 폴더인 것만 등록을 푼다
        d = self.run("vm.info", "-json", name, json_out=True, check=False) or {}
        for v in d.get("virtualMachines") or d.get("VirtualMachines") or []:
            path = ((v.get("config") or {}).get("files") or {}).get("vmPathName") or ""
            if path.endswith(f"] {folder}/{name}.vmx"):
                try:
                    self.run("vm.unregister", name)
                except EsxiError as e:
                    # 컨트롤러가 꺼진 뒤에도 ESXi 의 importVApp 작업은 '진행 중'으로 남아 임시 VM 을 잠근다 (12/29, 10분 넘게).
                    # 그 작업을 취소하면 ESXi 가 임시 VM 과 반쪽 파일을 지운다. 남의 가져오기일 수도 있어 자동으로 취소하지는 않음
                    if "current state" not in str(e):
                        raise
                    raise EsxiError("ESXi 가 지난번에 끊긴 노드 이미지 가져오기 작업을 아직 붙잡고 있습니다. ESXi 호스트 클라이언트의 "
                                    "모니터 → 작업에서 '가져오기(Import vApp)' 작업을 취소한 뒤 다시 적용하세요") from None
        # 설명 파일을 먼저 지워 반쪽이 다시 '있음'으로 보이지 않게. -t=false: 가상 디스크 관리자는 ddb.deletable=false 디스크를 거부
        for f in sorted(self._image_files(name), key=lambda x: x != f"{name}.vmdk"):
            self.run("datastore.rm", "-t=false", "-f", "-ds", self.cfg.datastore, f"{folder}/{f}")

    # ---- VM 목록 (주석이 원본)
    def vms(self):
        paths = [l for l in self.run("find", "/", "-type", "m").splitlines() if l.strip()]
        if not paths:
            return []
        d = self.run("vm.info", "-json", *paths, json_out=True)
        out = []
        for v in d.get("virtualMachines") or d.get("VirtualMachines") or []:
            cfg = v.get("config") or {}
            rt = v.get("runtime") or {}
            g = v.get("guest") or {}
            ann = cfg.get("annotation") or ""
            meta = None
            if ann.startswith(TAG):
                try:
                    meta = json.loads(ann[len(TAG):])
                except ValueError:
                    meta = {}
            hw = cfg.get("hardware") or {}
            nics = [((x.get("macAddress") or "").lower(),
                     (x.get("backing") or {}).get("deviceName") or (x.get("deviceInfo") or {}).get("summary"))
                    for x in hw.get("device") or [] if x.get("macAddress")]
            out.append({
                "vm": v.get("name"), "power": rt.get("powerState"), "guest_ip": g.get("ipAddress"),
                "tools": g.get("toolsRunningStatus"), "cpu": hw.get("numCPU"), "mem": hw.get("memoryMB"),
                "nics": nics, "labkit": meta,
            })
        return out

    def mine(self, meta):
        """이 컨트롤러가 만든 노드인가. 주인은 컨트롤러 폴더(첫 설정마다 다름).
        같은 ESXi 를 여러 컨트롤러가 쓸 때 남의 노드를 보거나 지우지 않게. 주인이 없는 예전 노드는 모두에게 보임"""
        owner = (meta or {}).get("owner")
        return owner is None or owner == self.cfg.folder

    def nodes(self, everyone=False):
        """이 컨트롤러의 노드. everyone=True 는 다른 컨트롤러 것까지 (주소 겹침 확인용)"""
        return [v for v in self.vms() if v["labkit"] is not None and (everyone or self.mine(v["labkit"]))]

    def _own(self, vm):
        for v in self.vms():
            if v["vm"] == vm:
                if v["labkit"] is None:
                    raise EsxiError(f"{vm} 은 labkit 이 만든 VM 이 아님 — 건드리지 않음")
                if not self.mine(v["labkit"]):
                    raise EsxiError(f"{vm} 은 다른 컨트롤러({v['labkit'].get('owner')})의 노드 — 건드리지 않음")
                return v
        raise EsxiError(f"{vm} 없음")

    # ---- 이미지
    def image_path(self, name):
        p = self.cfg.images.get(name)
        if not p:
            raise EsxiError(f"이미지 {name} 이 labkit.yml images 에 없음")
        return p

    def image_import(self, local_vmdk, name):
        folder = f"{self.cfg.folder}/images"
        self.run("datastore.mkdir", "-p", folder, check=False)
        dst = f"{folder}/{name}.vmdk"
        self.run("import.vmdk", "-ds", self.cfg.datastore, local_vmdk, dst)
        self.mark_image(name)
        return dst

    def mark_image(self, name):
        """가져오기가 끝까지 갔다는 표시 (image_state 가 본다)"""
        import os, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".ok", delete=False) as t:
            t.write(f"{name} imported {time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
        try:
            self.run("datastore.upload", "-ds", self.cfg.datastore, t.name, f"{self.cfg.folder}/images/{name}.ok")
        finally:
            os.unlink(t.name)

    # ---- 노드 생성
    def create(self, vm, image, cpu, mem, disk_gb, mac, meta, guestinfo, network=None):
        same = next((v for v in self.vms() if v["vm"] == vm), None)
        if same:
            if same["labkit"] is not None and not self.mine(same["labkit"]):
                raise EsxiError(f"{vm} 은 같은 ESXi 의 다른 컨트롤러({same['labkit'].get('owner')})가 쓰는 이름 — 다른 이름으로")
            raise EsxiError(f"{vm} 이 이미 있음")
        net = network or self.cfg.network
        ann = TAG + json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
        # 링크드 클론: 골든 이미지는 읽기 전용 부모, 노드는 변경분만 (몇 초, 거의 0 바이트)
        self.run("vm.create", "-on=false", f"-c={cpu}", f"-m={mem}", "-g=ubuntu64Guest",
                 "-firmware=efi", "-version=8.0.2", f"-ds={self.cfg.datastore}",
                 f"-disk={self.image_path(image)}", "-link=true", "-disk.controller=pvscsi",
                 f"-net={net}", "-net.adapter=vmxnet3", f"-net.address={mac}",
                 f"-annotation={ann}", vm)
        try:
            # 이미지보다 큰 디스크: thin 데이터 디스크를 붙이고 첫 부팅에 LVM 으로 합친다 (labkit-grow)
            if disk_gb and disk_gb > BASE_DISK_GB:
                self.run("vm.disk.create", "-vm", vm, "-name", f"{vm}/{vm}-data",
                         "-size", f"{disk_gb - BASE_DISK_GB}G")
            args = []
            for k, v in guestinfo.items():
                args += ["-e", f"{k}={v}"]
            # 인터넷 없는 랩: 노드 시계는 ESXi 호스트를 따라간다 (labkit.yml ntp 를 두면 chrony 가 그쪽으로)
            self.run("vm.change", "-vm", vm, "-sync-time-with-host=true", *args)
        except Exception:
            self.run("vm.destroy", vm, check=False)
            raise

    def power(self, vm, on=True):
        if not self.dry:
            self._own(vm)
        flags = ["-on"] if on else ["-off", "-force"]
        self.run("vm.power", *flags, vm, check=False)

    def destroy(self, vm):
        self._own(vm)
        self.run("vm.power", "-off", "-force", vm, check=False)
        self.run("vm.destroy", vm)

    def wait_ip(self, vm, timeout=300):
        if self.dry:
            return None
        t0 = time.time()
        while time.time() - t0 < timeout:
            for v in self.vms():
                if v["vm"] == vm and v["guest_ip"] and ":" not in v["guest_ip"]:   # IPv6 링크 로컬이 먼저 보일 수 있음
                    return v["guest_ip"]
            time.sleep(5)
        return None
