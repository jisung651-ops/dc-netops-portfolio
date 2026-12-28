"""포털 API — 패브릭 (PNETLab): 의도 · 작업 · 테넌트 정책 · 진단 · 이미지/교체 · 멀티 사이트.
포털 요청 처리기(web.make_handler)가 이 믹스인을 상속한다. self.send · self.cfg · self.who 는 처리기 쪽에 있다."""
import time

from .esxi import Esxi, EsxiError
from .jobs import busy_targets, fabric_busy, run_job
from .views import images_view, live_view, local_get, pnet_kicks, precheck_view, COLLECTOR


class FabricRoutes:
    def fabric_get(self, p):
        from .fabric import model, platforms, render, store
        parts = p.strip("/").split("/")
        if p == "/api/fabric":
            tg, multi = busy_targets()
            sc = getattr(self, "scope", None)
            fabs = [f for f in store.listing() if sc is None or f["name"] in sc]
            return self.send(200, {"pnet": store.pnet_public(), "fabrics": fabs, "busy": fabric_busy(),
                                   "busy_fabrics": tg, "busy_multi": multi,
                                   "pnet_kicks": pnet_kicks()})
        if p == "/api/fabric/images":
            s = store.secrets().get("pnet") or {}
            if not s.get("url"):
                raise ValueError("PNET 연결을 먼저 설정하세요")
            from .views import pnet_images
            avail = pnet_images(fresh=True)                       # 작업이 PNET 을 쓰는 중이면 마지막으로 본 목록
            if avail is None:
                raise ValueError("패브릭 작업이 PNETLab 을 쓰는 중 — 끝난 뒤 다시 하세요")
            rows, missing = platforms.catalog(set(avail))
            return self.send(200, {"images": rows, "missing": missing})
        if len(parts) == 4 and parts[3] == "history":
            from .fabric import policy
            return self.send(200, policy.history(parts[2]))
        if len(parts) == 4 and parts[3] == "baselines":
            from .fabric import baseline
            return self.send(200, {"baselines": baseline.listing(parts[2])})
        if len(parts) == 4 and parts[3] == "runs":
            from .fabric import runcmd
            return self.send(200, {"presets": runcmd.PRESETS, "runs": runcmd.runs(parts[2])})
        if len(parts) == 4 and parts[3] == "captures":
            from .fabric import capture
            fab, _ = store.load(parts[2])
            s = capture.settings()
            return self.send(200, {"targets": capture.targets(fab), "captures": capture.listing(parts[2]),
                                   "ready": bool(s["host"]), "limits": {"seconds": capture.MAX_SECONDS, "bytes": capture.MAX_BYTES},
                                   "busy": capture.LOCK.locked()})
        if len(parts) == 5 and parts[3] == "captures" and parts[4].endswith(".pcap"):
            from .fabric import capture
            cid = parts[4][:-5]
            return self.send(200, capture.pcap(parts[2], cid), "application/vnd.tcpdump.pcap",
                             headers={"Content-Disposition": f'attachment; filename="{parts[2]}-{cid}.pcap"'})
        if len(parts) == 5 and parts[3] == "runs":
            from .fabric import runcmd
            if parts[4].endswith(".txt"):
                rec = runcmd.run_get(parts[2], parts[4][:-4])
                return self.send(200, runcmd.as_text(rec).encode(), "text/plain; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{parts[2]}-{rec["id"]}.txt"'})
            return self.send(200, runcmd.run_get(parts[2], parts[4]))
        if len(parts) == 4 and parts[3] == "backups":
            from .fabric import policy
            return self.send(200, policy.backups(parts[2]))
        if len(parts) == 4 and parts[3] == "requests":
            from .fabric import policy
            return self.send(200, policy.requests(parts[2]))
        if len(parts) == 4 and parts[3] == "diff":
            import urllib.parse
            from .fabric import policy
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            dev = q.get("device", "")
            b = q.get("b") or next((x["id"] for x in policy.backups(parts[2]) if dev in x["devices"]), "")
            a = q.get("a") or policy.previous(parts[2], b, dev)
            if not a:
                return self.send(200, {"a": None, "b": b, "diff": ""})
            return self.send(200, {"a": a, "b": b, "diff": policy.config_diff(parts[2], dev, a, b)})
        if len(parts) == 6 and parts[3] == "backups":
            from .fabric import policy
            return self.send(200, policy.backup_file(parts[2], parts[4], parts[5]).encode(),
                             "text/plain; charset=utf-8")
        if len(parts) == 4 and parts[3] == "snapshots":
            from .fabric import snapshot
            return self.send(200, snapshot.snapshots(parts[2]))
        if len(parts) == 5 and parts[3] == "snapshots" and parts[4] == "diff":
            import urllib.parse
            from .fabric import snapshot
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            a, b = snapshot.load(parts[2], q.get("a", "")), snapshot.load(parts[2], q.get("b", ""))
            rows = snapshot.diff(a, b)
            return self.send(200, {"a": {k: a[k] for k in ("id", "time", "tag")}, "b": {k: b[k] for k in ("id", "time", "tag")},
                                   "rows": rows, "summary": snapshot.summary(rows)})
        if len(parts) == 4 and parts[3] == "techsupport":
            from .fabric import techsupport
            return self.send(200, techsupport.bundles(parts[2]))
        if len(parts) == 5 and parts[3] == "techsupport":
            from .fabric import techsupport
            p = techsupport.path_of(parts[2], parts[4])
            return self.send(200, p.read_bytes(), "application/gzip",
                             {"Content-Disposition": f'attachment; filename="labkit-techsupport-{parts[2]}-{parts[4]}"'})
        if len(parts) == 4 and parts[3] == "resources":
            from .fabric import resources
            fab, _ = store.load(parts[2])
            others = []
            for n in store.names():
                if n != parts[2]:
                    try:
                        others.append(store.load(n)[0])
                    except Exception:
                        pass
            return self.send(200, resources.usage(fab, others))
        if len(parts) == 4 and parts[3] == "live":
            return self.send(200, live_view(parts[2]))
        if len(parts) == 4 and parts[3] == "images":
            return self.send(200, images_view(parts[2]))
        if len(parts) == 4 and parts[3] == "endpoints":
            import urllib.parse
            from .fabric import endpoints
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("q", [""])[0]
            return self.send(200, {"endpoints": endpoints.view(parts[2], q=q), "moves": endpoints.moves(parts[2], 50),
                                   "stale_after": endpoints.STALE})
        if len(parts) == 4 and parts[3] == "interfaces":
            from .fabric import ports
            fab, _ = store.load(parts[2])
            vl = [{"id": v["id"], "tenant": t["name"]} for t in fab.tenants for v in t["vlans"]]
            return self.send(200, {**ports.status(fab), "vlans": vl,
                                   "intent": store.raw(parts[2]).get("interfaces") or []})
        if len(parts) == 3:
            from .fabric import policy
            fab, _ = store.load(parts[2])
            cfgs = {d.name: "\n".join(f"! ---- {st}\n" + "\n".join(render.lines(fab, d, st))
                                      for st in render.STAGES if render.lines(fab, d, st))
                    .replace(fab.admin_password, "********") for d in fab.devices}
            devs = [{"name": d.name, "role": d.role, "platform": d.platform.label, "image": d.image,
                     "asn": d.asn, "lo0": d.lo0, "vtep": d.vtep, "mgmt": d.mgmt_ip, "vip": d.vip or None,
                     "dci": ({"if": d.dci.ifname, "ip": d.dci.ip or None, "peers": len(d.dci_peers)} if d.dci else None),
                     "links": [{"if": l.ifname, "peer": l.peer, "peer_if": l.peer_if, "ip": l.ip} for l in d.links]}
                    for d in fab.devices]
            hosts = [{"name": h.name, "leaf": h.leaf, "if": h.leaf_if, "tenant": h.tenant, "vlan": h.vlan,
                      "ip": h.ip} for h in fab.hosts]
            return self.send(200, {"name": fab.name, "plan": model.summary(fab), "configs": cfgs,
                                   "raw": store.raw(parts[2]), "devices": devs, "hosts": hosts,
                                   "tenants": store.raw(parts[2]).get("tenants") or [],
                                   "mgmt": fab.mgmt and {k: v for k, v in fab.mgmt.items() if k != "routes"},
                                   "pending_requests": sum(r["status"] == "pending" for r in policy.requests(parts[2])),
                                   "built": policy.built(parts[2])})
        return self.send(404, {"error": "없음"})

    def fabric_post(self, p, b):
        import yaml
        from .fabric import model, store
        from .fabric.pnet import Pnet
        parts = p.strip("/").split("/")
        if p == "/api/fabric/pnet":
            cur = store.secrets()
            url, user = (b.get("url") or "").strip(), (b.get("user") or "").strip()
            pw = b.get("password") or (cur.get("pnet") or {}).get("password", "")
            if not url.startswith(("http://", "https://")) or not user or not pw:
                raise ValueError("PNET 주소(https://…)·계정·암호를 넣으세요")
            admin = b.get("admin_password") or cur.get("admin_password", "")
            if len(admin) < 8 or not (any(c.isupper() for c in admin) and any(c.islower() for c in admin)
                                      and any(c.isdigit() for c in admin)):
                raise ValueError("장비 관리자 암호는 8자 이상, 대문자·소문자·숫자 모두 (NX-OSv 첫 부팅 규칙)")
            from .fabric.deploy import pnet_brief
            with pnet_brief():
                Pnet(url, user, pw).login()                   # 실제로 붙는지 확인
            store.save_secrets(url, user, pw, admin)
            return self.send(200, {"ok": True, "pnet": store.pnet_public()})
        if p == "/api/fabric":
            d = {"name": (b.get("name") or "").strip(),
                 "spine": {"count": int(b.get("spine_count") or 2), "image": b.get("spine_image") or ""},
                 "leaf": {"count": int(b.get("leaf_count") or 2), "image": b.get("leaf_image") or ""},
                 "hosts_per_leaf": int(b.get("hosts_per_leaf") if b.get("hosts_per_leaf") not in (None, "") else 2)}
            if int(b.get("bgw_count") or 0):          # BGW (데모, EVPN Multi-Site)
                d["bgw"] = {"count": int(b["bgw_count"]), "image": b.get("bgw_image") or "",
                            "site_id": int(b.get("bgw_site") or 1), "dci_network": b.get("bgw_dci") or "pnet9"}
                if d["name"] in store.names() and store.raw(d["name"]).get("multisite"):
                    d["multisite"] = store.raw(d["name"])["multisite"]
            for role in ("spine", "leaf"):            # 장비마다 다른 이미지 (리프 제조사 섞기)
                each = [x for x in (b.get(f"{role}_images") or []) if x]
                if each:
                    d[role]["images"] = each
                    d[role]["image"] = d[role]["image"] or each[0]
            if isinstance(b.get("tenants"), list):
                d["tenants"] = b["tenants"]
            else:
                try:
                    d["tenants"] = yaml.safe_load(b.get("tenants_yaml") or "") or []
                except yaml.YAMLError as e:
                    raise ValueError(f"테넌트 YAML 오류: {e}")
            warn = None
            if b.get("mgmt", True):
                if d["name"] in store.names():
                    old = store.raw(d["name"]).get("mgmt")
                    if old:
                        d["mgmt"] = old
                try:
                    nodes = Esxi(self.cfg).nodes(everyone=True)
                except EsxiError as e:          # PNET 만 쓰거나 ESXi 가 꺼진 경우: 풀 + ARP 확인만으로 고른다
                    nodes, warn = [], f"ESXi 를 조회하지 못해 노드 주소는 빼지 못함 (ARP 로만 확인): {e}"
                store.allocate_mgmt(d, self.cfg, nodes)
            fab = store.save(d)
            out = {"ok": True, "name": fab.name, "plan": model.summary(fab)}
            if warn:
                out["warning"] = warn
            return self.send(200, out)
        if len(parts) == 4 and parts[3] in ("up", "push", "verify", "check", "backup", "snapshot", "techsupport"):
            return self.fabric_job(parts[3], parts[2], replace=bool(b.get("replace", True)))
        if len(parts) == 5 and parts[3] == "images" and parts[4] == "precheck":
            return self.send(200, precheck_view(parts[2], b.get("device"), b.get("image") or None, live=True))
        if len(parts) == 4 and parts[3] == "replace":
            pc = precheck_view(parts[2], b.get("device"), b.get("image") or None, live=False)
            if not pc["ok"]:
                raise ValueError("사전 점검 실패: " + "; ".join(c["detail"] for c in pc["checks"] if c["level"] == "bad"))
            return self.fabric_job("replace", parts[2], device=b.get("device"), image=b.get("image") or None)
        if len(parts) == 4 and parts[3] == "path":
            from .fabric import path
            fab, _ = store.load(parts[2])
            return self.send(200, path.analyze(fab, b.get("src"), b.get("dst")))
        if len(parts) == 5 and parts[3] == "remediate" and parts[4] == "preview":
            return self.fabric_job("remediate.preview", parts[2])
        if len(parts) == 4 and parts[3] == "rollback":
            from .fabric import policy
            t = policy.rollback_target(parts[2], str(b.get("time", "")))
            return self.fabric_job("tenant.preview", parts[2], tenants=t["tenants"], interfaces=t["interfaces"], hosts=t.get("hosts"),
                                   freeform=t.get("freeform"),
                                   note=f"되돌리기: {b.get('time')} 적용 전으로")
        if len(parts) == 6 and parts[3] == "requests" and parts[5] in ("approve", "reject"):
            from .fabric import policy
            r = policy.request_get(parts[2], parts[4])
            if r["status"] != "pending":
                raise ValueError(f"이미 처리된 요청 ({r['status']})")
            if parts[5] == "reject":
                return self.send(200, policy.request_set(parts[2], parts[4], status="rejected", by=getattr(self, "who", ""),
                                                         decided=time.strftime("%Y-%m-%d %H:%M:%S")))
            from . import rbac
            from .fabric import impact
            rbac.check_approver(r, getattr(self, "who", ""))
            if impact.needs_confirm(r) and str(b.get("confirm") or "") != parts[2]:
                raise ValueError(f"영향 높음 요청입니다 — 확인했으면 confirm 에 패브릭 이름({parts[2]})을 넣어 승인하세요")
            return self.fabric_job("request.approve", parts[2], request=r)
        if len(parts) == 5 and parts[3] == "tenants" and parts[4] in ("preview", "apply"):
            tenants = b.get("tenants")
            if not isinstance(tenants, list):
                raise ValueError("tenants 목록이 필요")
            store.with_tenants(parts[2], tenants)          # 형식 오류는 바로 400
            if parts[4] == "apply":
                from . import rbac
                if rbac.settings()["separate_approval"]:
                    raise ValueError("승인 분리가 켜져 있어 바로 적용할 수 없습니다. 미리 보기로 요청을 만들고 다른 사람이 승인합니다")
            note = str(b.get("note") or "")[:200] or None
            return self.fabric_job(f"tenant.{parts[4]}", parts[2], tenants=tenants, note=note,
                                   label="confirmed" if str(b.get("confirm") or "") == parts[2] else None)
        if len(parts) == 4 and parts[3] == "import":
            return self.fabric_job("import", parts[2])
        if len(parts) == 4 and parts[3] == "baselines":
            return self.fabric_job("baseline.save", parts[2], label=str(b.get("label") or "")[:40])
        if len(parts) == 4 and parts[3] == "capture":
            return self.capture_job(parts[2], b)
        if len(parts) == 4 and parts[3] in ("run", "search"):
            from .fabric import runcmd
            fab, _ = store.load(parts[2])
            if parts[3] == "run":
                return self.send(200, runcmd.run(fab, b.get("devices") or [], b.get("commands") or [], who=getattr(self, "who", "")))
            return self.send(200, runcmd.search(fab, b.get("q"), bool(b.get("regex")), bool(b.get("live"))))
        if len(parts) == 6 and parts[3] == "baselines" and parts[5] in ("preview", "reset", "delete"):
            from .fabric import baseline
            baseline.get(parts[2], parts[4])                  # 없는 기준점은 바로 400
            mode = b.get("mode", "quick")
            if parts[5] == "reset":
                from . import rbac
                if mode not in ("quick", "full"):
                    raise ValueError("mode: quick(빠른) 또는 full(완전)")
                if rbac.settings()["separate_approval"] and getattr(self, "role", "") != "admin":
                    raise ValueError("승인 분리가 켜져 있어 초기화는 관리자만 할 수 있습니다")
            return self.fabric_job(f"baseline.{parts[5]}", parts[2], baseline_id=parts[4], label=mode)
        if len(parts) == 5 and parts[3] == "freeform" and parts[4] == "preview":
            ff = b.get("freeform")
            if not isinstance(ff, dict):
                raise ValueError("freeform {장비: 설정} 이 필요")
            store.with_intent(parts[2], freeform=ff)       # 형식 오류 · 금지 줄은 바로 400
            return self.fabric_job("tenant.preview", parts[2], freeform=ff, note="자유 설정 변경")
        if len(parts) == 5 and parts[3] == "interfaces" and parts[4] == "preview":
            ifs, hs = b.get("interfaces"), b.get("hosts")
            if not isinstance(ifs, list) or (hs is not None and not isinstance(hs, list)):
                raise ValueError("interfaces 목록이 필요 (hosts 는 목록)")
            store.with_intent(parts[2], interfaces=ifs, hosts=hs)    # 형식 오류는 바로 400
            return self.fabric_job("tenant.preview", parts[2], interfaces=ifs, hosts=hs, note="인터페이스 변경")
        return self.send(404, {"error": "없음"})

    def fabric_search(self, b):
        """모든 패브릭(맡은 범위 안)의 마지막 백업에서 찾기 — 장비는 건드리지 않음"""
        from .fabric import runcmd, store
        sc = getattr(self, "scope", None)
        out = []
        for n in store.names():
            if sc is not None and n not in sc:
                continue
            try:
                r = runcmd.search(store.load(n)[0], b.get("q"), bool(b.get("regex")), live=False)
            except ValueError as e:
                if "정규식" in str(e) or "두 글자" in str(e):
                    raise
                continue
            for x in r["devices"]:
                if x["hits"]:
                    out.append({"fabric": n, **x})
        return self.send(200, {"source": "backup", "pattern": str(b.get("q") or "").strip(), "devices": out,
                               "total": sum(len(x["hits"]) for x in out)})

    def orch_post(self, p, b):
        from .fabric import orch
        parts = p.strip("/").split("/")
        if p == "/api/orch/templates":
            return self.send(200, orch.put(b.get("tenant") or {}, [str(x) for x in b.get("sites") or []]))
        if p == "/api/orch/import":
            return self.send(200, orch.from_site(str(b.get("fabric", "")), str(b.get("tenant", ""))))
        if p == "/api/orch/catalog/suggest":
            from .fabric import orch_catalog
            return self.send(200, orch_catalog.suggest(str(b.get("preset", "")), [str(x) for x in b.get("sites") or []],
                                                       (b.get("name") or "").strip() or None))
        if p == "/api/orch/multisite":
            from .fabric import multisite
            multisite.save(b.get("sites") or [], b.get("subnet"), b.get("mtu"))
            return self.send(200, multisite.plan())
        if p == "/api/orch/multisite/deploy":
            from . import rbac
            if b.get("apply") and rbac.settings()["separate_approval"]:
                raise ValueError("승인 분리가 켜져 있어 사이트 연결은 요청만 만듭니다. 각 패브릭에서 다른 사람이 승인합니다")
            return self.ms_deploy(bool(b.get("apply")))
        if p == "/api/orch/multisite/verify":
            return self.ms_verify()
        if len(parts) == 5 and parts[2] == "templates" and parts[4] == "delete":
            orch.delete(parts[3])
            return self.send(200, {"ok": True})
        if len(parts) == 5 and parts[2] == "templates" and parts[4] == "deploy":
            from . import rbac
            if b.get("apply", True) and rbac.settings()["separate_approval"]:
                raise ValueError("승인 분리가 켜져 있어 배포는 요청만 만듭니다. 각 패브릭에서 다른 사람이 승인합니다")
            return self.orch_deploy(parts[3], bool(b.get("apply", True)))
        return self.send(404, {"error": "없음"})

    def ms_deploy(self, apply):
        """사이트 연결(데모): 의도와 다른 사이트마다 multisite 절을 바꾼 변경 요청 (apply 면 차례로 적용)"""
        from .fabric import deploy, multisite, policy, store
        if fabric_busy():
            raise ValueError("다른 패브릭 작업이 진행 중입니다 (PNET 계정 세션이 하나뿐)")
        pl = multisite.plan()
        todo = multisite.todo(pl)
        if not pl["ok"] and any(blk for _, blk, _ in todo):
            raise ValueError("점검에서 막힌 항목이 있음: " + "; ".join(c["what"] for c in pl["checks"] if c["level"] == "bad"))
        if not todo:
            raise ValueError("모든 사이트가 이미 설정대로 — 배포할 것 없음")
        for f, blk, _ in todo:
            store.with_intent(f, multisite=blk)        # 형식 오류는 바로 400
        who = getattr(self, "who", "orchestrator")

        def work(j):
            say = lambda m: j.log.append(f"{time.strftime('%H:%M:%S')}  {m}")
            out = []
            for f, blk, what in todo:
                say(f"── 사이트 {f}: {what} (데모)")
                fab, pcfg = store.load(f)
                new_fab, raw_new = store.with_intent(f, multisite=blk)
                note = f"멀티 사이트 {what} (데모)"
                with policy.busy(f):
                    r = deploy.Run(fab, pcfg, log=j.log.append)
                    try:
                        pv = policy.preview(r, fab, new_fab)
                        req = policy.request_new(f, "tenant", pv, who=who, multisite=blk, note=note)
                        n = sum(len(x["delete"]) + len(x["add"]) for x in pv["devices"].values())
                        say(f"{f}: 변경 요청 {req['id']} (장비 줄 {n})")
                        if not apply:
                            out.append({"fabric": f, "request": req["id"], "status": "pending"})
                            continue
                        policy.request_set(f, req["id"], status="applying", decided=time.strftime("%Y-%m-%d %H:%M:%S"))

                        def saved(raw_new=raw_new):
                            store.save_raw(raw_new)
                        try:
                            e = policy.apply(r, fab, new_fab, who=who, on_pushed=saved, expect=req["devices"], note=note)
                        except Exception as x:
                            policy.request_set(f, req["id"], status="failed", error=str(x)[:300])
                            raise
                        policy.request_set(f, req["id"], status="applied", by=who, backup=e.get("backup"), delta=e.get("delta"))
                        say(f"{f}: 적용 끝 · {'준수' if e.get('compliant') else '준수 차이 남음'}")
                        out.append({"fabric": f, "request": req["id"], "status": "applied", "compliant": e.get("compliant")})
                    finally:
                        r.close()
            return {"ok": True, "sites": out}
        j = run_job("fabric.multisite.deploy", "multisite", work)
        return self.send(202, j.view())

    def capture_job(self, name, b):
        """패킷 캡처: 장비를 바꾸지 않으므로 패브릭 작업 잠금 밖에서 돈다 (캡처끼리만 한 번에 하나)"""
        from .fabric import capture, deploy, policy, store
        fab, pcfg = store.load(name)
        if not policy.built(name):
            raise ValueError(f"아직 PNETLab 에 짓지 않은 패브릭입니다 ({name})")
        dev, port = str(b.get("device") or ""), str(b.get("port") or "")
        secs, flt = int(b.get("seconds") or 30), str(b.get("filter") or "")
        if not 1 <= secs <= capture.MAX_SECONDS or not capture.FILTER_RE.match(flt.strip()):
            raise ValueError(f"시간 1~{capture.MAX_SECONDS}초 · 필터는 tcpdump 식 글자만")
        if capture.LOCK.locked():
            raise ValueError("다른 캡처가 진행 중 — 한 번에 하나만 합니다")
        who = getattr(self, "who", "portal")

        def work(j):
            r = deploy.Run(fab, pcfg, log=j.log.append)
            return {"ok": True, **capture.run(r, fab, dev, port, secs, flt, who=who, say=r.say)}
        j = run_job("capture.run", name, work)
        return self.send(202, j.view())

    def ms_verify(self):
        """사이트 연결(데모) 확인: BGW 마다 DCI 이웃 · 사이트 사이 호스트 ping (늘인 VLAN 은 L2, 같은 테넌트 다른 VLAN 은 L3)"""
        from .fabric import deploy, multisite, store
        if fabric_busy():
            raise ValueError("다른 패브릭 작업이 진행 중입니다 (PNET 계정 세션이 하나뿐)")
        sites = [s for s in multisite.settings()["sites"] if store.raw(s).get("multisite")]
        if len(sites) < 2:
            raise ValueError("이어진 사이트가 2개 이상이어야 함 — 먼저 연결을 배포하세요")

        def work(j):
            res = multisite.verify(sites, lambda f, pcfg, fab: deploy.Run(fab, pcfg, log=j.log.append))
            return {"ok": res["ok"], **res}
        j = run_job("fabric.multisite.verify", "multisite", work)
        return self.send(202, j.view())

    def orch_deploy(self, name, apply):
        """템플릿을 사이트마다 변경 요청으로 (apply 면 차례로 적용). 한 사이트가 실패하면 거기서 멈춘다"""
        from .fabric import deploy, orch, policy, store
        if fabric_busy():
            raise ValueError("다른 패브릭 작업이 진행 중입니다 (PNET 계정 세션이 하나뿐)")
        todo = orch.plan(name)
        if not todo:
            raise ValueError("모든 사이트가 템플릿과 같음 — 배포할 것 없음")
        for f, new, _ in todo:
            store.with_tenants(f, new)                 # 형식 · 겹침은 바로 400

        def work(j):
            say = lambda m: j.log.append(f"{time.strftime('%H:%M:%S')}  {m}")
            out = []
            for f, new, what in todo:
                say(f"── 사이트 {f}: {what}")
                fab, pcfg = store.load(f)
                new_fab, raw_new = store.with_tenants(f, new)
                note = f"오케스트레이터 템플릿 {name}: {what}"
                with policy.busy(f):
                    r = deploy.Run(fab, pcfg, log=j.log.append)
                    try:
                        pv = policy.preview(r, fab, new_fab)
                        req = policy.request_new(f, "tenant", pv, who=getattr(self, "who", "orchestrator"), tenants=new, note=note)
                        n = sum(len(x["delete"]) + len(x["add"]) for x in pv["devices"].values())
                        say(f"{f}: 변경 요청 {req['id']} (장비 줄 {n})")
                        if not apply:
                            out.append({"fabric": f, "request": req["id"], "status": "pending"})
                            continue
                        policy.request_set(f, req["id"], status="applying", decided=time.strftime("%Y-%m-%d %H:%M:%S"))

                        def saved(raw_new=raw_new):
                            store.save_raw(raw_new)
                        try:
                            e = policy.apply(r, fab, new_fab, who=getattr(self, "who", "orchestrator"), on_pushed=saved, expect=req["devices"], note=note)
                        except Exception as x:
                            policy.request_set(f, req["id"], status="failed", error=str(x)[:300])
                            raise
                        policy.request_set(f, req["id"], status="applied", backup=e.get("backup"), delta=e.get("delta"))
                        if not any(t["name"] == name for t in new):
                            orch.forget_removed(name, f)
                        say(f"{f}: 적용 끝 · {'준수' if e.get('compliant') else '준수 차이 남음'}")
                        out.append({"fabric": f, "request": req["id"], "status": "applied", "compliant": e.get("compliant")})
                    finally:
                        r.close()
            return {"ok": True, "sites": out}
        j = run_job("fabric.orch.deploy", name, work)
        return self.send(202, j.view())

    def fabric_job(self, action, name, replace=True, tenants=None, note=None, request=None, interfaces=None, hosts=None,
                   freeform=None, device=None, image=None, multisite=None, baseline_id=None, label=None):
        from .fabric import deploy, policy, store
        if fabric_busy(name):                                     # 다른 패브릭 작업은 같이 돌 수 있음 (PNET 은 deploy.PNET_LOCK 으로 한 줄)
            raise ValueError(f"{name} 에 진행 중인 작업이 있습니다 (또는 여러 패브릭을 만지는 멀티 사이트 작업)")
        fab, pcfg = store.load(name)
        if action not in ("up", "import", "down") and not policy.built(name):
            raise ValueError(f"아직 PNETLab 에 짓지 않은 패브릭입니다 ({name}) — 먼저 짓기를 하세요")
        who = getattr(self, "who", "portal")                      # 감사 · 변경 이력 · 요청에 남는 이름

        def work(j):
            with policy.busy(name):
                return work2(j)

        def work2(j):
            r = deploy.Run(fab, pcfg, log=j.log.append)
            try:
                if action in ("tenant.preview", "remediate.preview"):
                    if action == "tenant.preview":
                        new, _ = store.with_intent(name, tenants, interfaces, hosts, freeform, multisite)
                        pv = policy.preview(r, fab, new)
                        empty = "바뀐 의도 없음 — 장비와 의도의 차이만 맞춤"
                    else:
                        pv = policy.remediate_preview(r, fab)
                        empty = "의도와 다른 곳 없음"
                    if note:
                        r.say(note)
                    for line in pv["changes"] or [empty]:
                        r.say(line)
                    for dn, x in pv["devices"].items():
                        r.say(f"{dn}: 지울 줄 {len(x['delete'])} · 넣을 줄 {len(x['add'])} ({x['via']})")
                    req = None
                    if any(x["delete"] or x["add"] for x in pv["devices"].values()) or action == "tenant.preview":
                        req = policy.request_new(name, action.split(".")[0], pv, who=who, tenants=tenants,
                                                 interfaces=interfaces, hosts=hosts, freeform=freeform, note=note,
                                                 multisite=multisite)
                        r.say(f"변경 요청 {req['id']} — 승인하면 적용")
                    return {"ok": True, **pv, "request": req and req["id"]}
                if action == "request.approve":
                    rq = request
                    policy.request_set(name, rq["id"], status="applying", decided=time.strftime("%Y-%m-%d %H:%M:%S"))
                    try:
                        if rq["kind"] == "tenant":
                            new, raw_new = store.with_intent(name, rq.get("tenants"), rq.get("interfaces"), rq.get("hosts"),
                                                             rq.get("freeform"), rq.get("multisite"))

                            def saved():
                                store.save_raw(raw_new)
                                r.say("의도 파일 저장")
                            e = policy.apply(r, fab, new, who=who, on_pushed=saved, expect=rq["devices"],
                                             note=rq.get("note"))
                        else:
                            e = policy.remediate(r, fab, who=who, expect=rq["devices"])
                    except policy.StaleRequest as x:
                        policy.request_set(name, rq["id"], status="stale", error=str(x))
                        raise
                    except Exception as x:
                        policy.request_set(name, rq["id"], status="failed", error=str(x)[:300])
                        raise
                    policy.request_set(name, rq["id"], status="applied", by=who, backup=e.get("backup"), delta=e.get("delta"))
                    return {"ok": True, **e}
                if action == "tenant.apply":
                    new, raw_new = store.with_tenants(name, tenants)
                    def saved():
                        store.save_raw(raw_new)
                        r.say("의도 파일 저장")
                    e = policy.apply(r, fab, new, who=who, on_pushed=saved, guard=label == "confirmed")
                    return {"ok": True, **e}
                if action == "check":
                    res = policy.check(r, fab)
                    for dn, x in res["devices"].items():
                        miss = sum(len(v) for v in x["stages"].values())
                        extra = len(x["extra"])
                        r.say(f"{dn}: " + ("준수" if x["ok"] else f"빠진 줄 {miss} · 의도에 없는 것 {extra}"))
                    return {**res, "ok": True, "compliant": res["ok"]}       # 차이는 점검 결과 — 작업 실패가 아님
                if action == "techsupport":
                    from .fabric import techsupport
                    try:
                        logs = local_get(COLLECTOR, f"/logs?fabric={name}&limit=2000")
                    except (OSError, ValueError):
                        logs = []
                    res = techsupport.collect(r, fab, logs, say=r.say)
                    r.say(f"묶음 {res['file']} ({res['size'] // 1024} KB)")
                    return {"ok": True, **res}
                if action == "import":
                    from .fabric import brownfield
                    r.say("[i1] 리프 running-config 읽기 (장비는 바꾸지 않음)")
                    cfgs = {}

                    def rd(d):
                        cfgs[d.name] = r.driver(d.name, d.platform.name).running()
                    r.each(fab.by_role("leaf"), rd)
                    res = brownfield.discover(fab, cfgs)
                    W = {"new": "새로 찾음", "diff": "의도와 다름", "missing": "장비에 없음"}
                    for x in res["rows"]:
                        r.say(f"{W[x['what']]}: {x['tenant']}{' VLAN ' + str(x['vlan']) if x['vlan'] else ''} — {x['detail']}")
                    for c in res["conflicts"]:
                        r.say(f"주의: {c}")
                    if not res["rows"]:
                        r.say("장비의 테넌트가 의도와 같음 — 가져올 것 없음")
                    res["merged"] = brownfield.merged(fab, res["tenants"])
                    policy.mark_built(name)                     # 장비가 있는 패브릭 → 관제 대상
                    for t in res["tenants"]:
                        t.pop("_leaves", None)
                    return {"ok": True, **res}
                if action == "replace":
                    from .fabric import lifecycle

                    def save_image(img):
                        _, rw = store.with_image(name, device, img)
                        store.save_raw(rw)
                    e = lifecycle.replace(r, fab, device, image=image, who=who,
                                          reload_fab=lambda: store.load(name)[0], save_image=save_image)
                    return {"ok": True, **e}
                if action.startswith("baseline."):
                    from .fabric import baseline

                    def save_intent(raw_i):
                        store.save_raw({**raw_i, "name": name})
                        r.say("의도 파일을 기준점 것으로 되돌림")
                    if action == "baseline.save":
                        m = baseline.save(r, fab, store.raw(name), label=label, who=who)
                        r.say(f"기준점 '{m['label']}' ({m['id']}) 저장 — 장비 {len(m['devices'])}대")
                        return {"ok": True, "baseline": m["id"]}
                    if action == "baseline.preview":
                        pv = baseline.preview(r, fab, baseline_id)
                        for dn, x in pv.items():
                            r.say(f"{dn}: " + (("되돌릴 차이 없음" if not x["lines"] else f"되돌릴 줄 {x['lines']}") if x["ok"]
                                               else f"확인 못 함 — {x['text'][:120]}"))
                        return {"ok": True, "devices": pv}
                    if action == "baseline.delete":
                        baseline.delete(r, fab, baseline_id, who=who)
                        r.say(f"기준점 {baseline_id} 지움")
                        return {"ok": True}
                    if label == "full":
                        res = baseline.reset_full(lambda: deploy.Run(*store.load(name), log=j.log.append), fab, baseline_id,
                                                  save_intent, who=who)
                    else:
                        res = baseline.reset_quick(r, fab, baseline_id, save_intent, who=who)
                    nf = store.load(name)[0]
                    r2 = deploy.Run(nf, pcfg, log=j.log.append)
                    hosts_ok = True
                    try:
                        if label != "full" and nf.hosts:
                            # rollback 은 스위치만 되돌린다. 그사이 VLAN 을 옮긴 호스트는 IP 가 새 VLAN 것으로 남아 있음 (12/27 실측)
                            r.say("[r3h] 호스트 주소를 기준점 것으로")
                            r.close()                          # 호스트 콘솔은 PNET 을 쓰므로 앞 Run 의 잠금을 놓음
                            try:
                                r2.hosts()
                            except Exception as e:     # noqa: BLE001 — 스위치는 이미 되돌렸으니 경고로만
                                hosts_ok = False
                                r.say(f"주의: 호스트 확인 실패 — {e} (검증으로 다시 확인하세요)")
                        r.say("[r4] 준수 점검 (되돌린 의도와 장비 비교)")
                        chk = policy.check(r2, nf, who=who)
                    finally:
                        r2.close()
                    r.say("기준점과 같음 · 준수" if chk["ok"] else "주의: 의도와 다른 곳이 남음 — 준수 화면을 보세요")
                    return {"ok": True, **res, "compliant": chk["ok"], "hosts_ok": hosts_ok}
                if action == "snapshot":
                    from .fabric import snapshot
                    sp = snapshot.take(r, fab, "manual")
                    r.say(f"스냅숏 {sp['id']} (장비 {len(sp['devices'])})")
                    return {"ok": True, "snapshot": sp["id"]}
                if action == "backup":
                    bid = policy.backup(r, fab)
                    policy.log_change(name, {"action": "backup", "result": "done", "backup": bid, "who": who})
                    r.say(f"백업 {bid}")
                    return {"ok": True, "backup": bid}
                if action == "up":
                    r.up(replace=replace)
                    policy.mark_built(name)
                elif action == "push":
                    r.push()
                elif action == "verify":
                    r.connect()
                    for st in ("underlay", "overlay", "tenant"):
                        r.say(f"[v] {st}")
                        r.check(st)
                    r.hosts()
                else:
                    r.down()
                    store.remove(name)
            finally:
                r.close()
            return {"ok": True}
        j = run_job(f"fabric.{action}", name, work)
        return self.send(202, j.view())
