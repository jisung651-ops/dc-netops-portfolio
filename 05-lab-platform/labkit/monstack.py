"""컨트롤러 안의 관제 스택: Prometheus + Grafana + gnmic 컨테이너 (이미지는 컨트롤러 저장소에서).

  sudo python3 -m labkit.monstack install     설정 파일 쓰기 + 컨테이너가 없으면 띄움 (labkit-monitor 가 뜰 때마다)

gnmic 은 장비가 밀어 주는 gNMI(10초)를 받아 Prometheus 로 낸다. 대상 목록(targets.yml)은 labkit-monitor 가 패브릭
의도에서 만들어 쓰고 gnmic 이 30초마다 다시 읽는다 (재시작 없음).
모두 127.0.0.1 에만 연다. 밖에서는 포털이 로그인을 확인한 뒤 /grafana/ 로 중계한다
(그래서 Grafana 는 익명 보기 전용, 로그인 화면 없음). 경보 규칙은 Prometheus 가 계산하고 포털이 읽는다.
"""
import argparse
import hashlib
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

ROOT = Path("/var/lib/labkit/monitor")
REG = "localhost:5000"
PROM_IMAGE = "prom/prometheus:v3.1.0"
GRAFANA_IMAGE = "grafana/grafana:11.4.0"
GNMIC_IMAGE = "openconfig/gnmic:0.40.0"
PROM_PORT, GRAFANA_PORT, COLLECTOR, GNMIC_PORT = 9090, 3000, "127.0.0.1:9108", 9804
IMAGES = (PROM_IMAGE, GRAFANA_IMAGE, GNMIC_IMAGE)

PROM_YML = f"""# labkit 이 만듦 (labkit.monstack). 손으로 고치면 다음 시작 때 덮어씀
global: {{scrape_interval: 30s, evaluation_interval: 30s}}
rule_files: [/etc/prometheus/rules.yml]
scrape_configs:
  - job_name: labkit
    static_configs: [{{targets: ["{COLLECTOR}"]}}]
  - job_name: gnmi
    scrape_interval: 10s
    static_configs: [{{targets: ["127.0.0.1:{GNMIC_PORT}"]}}]
"""

# gNMI 구독 (lab6 · lab8 에서 쓰던 것을 일반화). 함정: export-timestamps 를 켜면 지워진 계열이 5분 살아 있음 → 끔
GNMIC_YML = f"""# labkit 이 만듦 (labkit.monstack). 대상은 targets.yml (labkit-monitor 가 씀)
encoding: json_ietf
timeout: 20s
log: true
loader:
  type: file
  path: /etc/labkit-gnmic/targets.yml
  interval: 30s
subscriptions:
  counters:
    paths:
      - /interfaces/interface/state/counters/in-octets
      - /interfaces/interface/state/counters/out-octets
      - /interfaces/interface/state/counters/in-errors
      - /interfaces/interface/state/counters/in-discards
    stream-mode: sample
    sample-interval: 10s
  state:
    paths:
      - /interfaces/interface/state/oper-status
      - /network-instances/network-instance/protocols/protocol/bgp/neighbors/neighbor/state/session-state
    stream-mode: sample
    sample-interval: 10s
outputs:
  prom:
    type: prometheus
    listen: 127.0.0.1:{GNMIC_PORT}
    metric-prefix: gnmi
    append-subscription-name: false
    expiration: 30s
    event-processors: [ports, state-num]
processors:
  ports:
    # 의도에 있는 포트만 남기고 labkit 이름(Ethernet1/1)을 붙인다 (NX-OS 는 64포트를 다 보냄).
    # NX-OSv(가상)는 카운터를 2^32 배로 밀어 보낸다 (12/26 CLI 와 비교: 71656 ↔ 306385787027456, json · proto 모두) → 정확한 배수일 때만 되돌림
    event-starlark:
      source: |
        def norm(k):
          # 'openconfig:interfaces/...', 'openconfig-interfaces:state/...' → 모듈 이름을 떼어 두 벤더 지표 이름을 같게
          return "/".join([x.split(":")[-1] for x in k.split("/")])
        def apply(*events):
          out = []
          for e in events:
            for k in list(e.values.keys()):
              n = norm(k)
              if n != k:
                e.values[n] = e.values.pop(k)
            ports = e.tags.get("ports", "")
            if "ports" in e.tags:
              e.tags.pop("ports")
            name = e.tags.get("interface_name")
            if name != None:
              m = dict([p.split("=") for p in ports.split(",") if "=" in p])
              if name not in m:
                continue
              e.tags["interface"] = m[name]
              if e.tags.get("platform") == "nxos":
                for k in list(e.values.keys()):
                  if "/counters/" in k:
                    v = int(e.values[k])
                    if v >= 4294967296 and v % 4294967296 == 0:
                      e.values[k] = v // 4294967296
            out.append(e)
          return out
  state-num:
    event-strings:
      value-names: [".*oper-status$", ".*session-state$"]
      transforms:
        - replace: {{apply-on: value, old: "^(UP|ESTABLISHED|up|established)$", new: "1"}}
        - replace: {{apply-on: value, old: "^[A-Za-z_]+$", new: "0"}}
"""

# 경보: 이름 · 식 · 지속 · 등급 · 설명
RULES = [
    ("DeviceUnreachable", "labkit_device_up == 0", "1m", "critical", "{{ $labels.device }} API 응답 없음"),
    ("BgpSessionDown", "labkit_bgp_session_up == 0", "1m", "critical",
     "{{ $labels.device }} → {{ $labels.peer_name }} ({{ $labels.afi }}) BGP 끊김"),
    ("FabricLinkDown", 'labkit_interface_oper_up{kind="fabric"} == 0', "30s", "critical",
     "{{ $labels.device }} {{ $labels.interface }} → {{ $labels.peer }} 링크 다운"),
    ("HostPortDown", 'labkit_interface_oper_up{kind="host"} == 0', "2m", "warning",
     "{{ $labels.device }} {{ $labels.interface }} ({{ $labels.peer }}) 다운"),
    ("VtepPeerMissing", "labkit_vtep_peers < labkit_vtep_peers_expected", "2m", "warning",
     "{{ $labels.device }} 원격 VTEP {{ $value }}개 (모자람)"),
    ("ConfigDrift", "labkit_compliance_ok == 0", "0m", "warning", "{{ $labels.device }} 설정이 의도와 다름"),
    ("HighCpu", "labkit_cpu_used_percent > 90", "5m", "warning", "{{ $labels.device }} CPU {{ $value }}%"),
    # 이상 감지 (kind=anomaly): 1시간 기준선에서 벗어남 · 짧은 시간에 몰림. 고정 문턱만으로는 안 보이는 것
    ("RouteDrop", "labkit_vrf_routes < 0.7 * avg_over_time(labkit_vrf_routes[1h]) and avg_over_time(labkit_vrf_routes[1h]) >= 3",
     "2m", "warning", "{{ $labels.device }} VRF {{ $labels.vrf }} 경로 급감 ({{ $value }}개, 1시간 평균의 70% 아래)", "anomaly"),
    ("EndpointDrop", "labkit_endpoints_active < 0.5 * avg_over_time(labkit_endpoints_active[1h]) and avg_over_time(labkit_endpoints_active[1h]) >= 2",
     "3m", "warning", "{{ $labels.fabric }} 엔드포인트 급감 ({{ $value }}개, 1시간 평균의 절반 아래)", "anomaly"),
    ("EndpointFlap", "increase(labkit_endpoint_moves_total[10m]) >= 3", "0m", "warning",
     "{{ $labels.fabric }} 엔드포인트 이동이 잦음 (10분에 {{ $value }}회) — 루프 · 중복 MAC 의심", "anomaly"),
    ("InterfaceErrors", "rate(gnmi_interfaces_interface_state_counters_in_errors[5m]) > 0", "5m", "warning",
     "{{ $labels.device }} {{ $labels.interface }} 받는 쪽 에러가 계속 늘어남", "anomaly"),
    ("SyslogErrorBurst", 'sum by (fabric, device) (increase(labkit_syslog_messages_total{severity=~"emerg|alert|crit|err"}[5m])) > 10',
     "0m", "warning", "{{ $labels.device }} 오류 로그가 몰림 (5분에 {{ $value }}건)", "anomaly"),
    ("CpuSpike", "labkit_cpu_used_percent > avg_over_time(labkit_cpu_used_percent[1h]) + 3 * stddev_over_time(labkit_cpu_used_percent[1h]) "
     "and labkit_cpu_used_percent > 60", "5m", "warning", "{{ $labels.device }} CPU 가 평소보다 크게 높음 ({{ $value }}%)", "anomaly"),
    ("HighMemory", "labkit_memory_used_percent > 92", "10m", "warning", "{{ $labels.device }} 메모리 {{ $value }}%"),
    ("SlowPoll", "labkit_poll_duration_seconds > 15", "5m", "info", "{{ $labels.device }} API 응답이 느림 ({{ $value }}초)", "anomaly"),
]


def rules_yml():
    rs = []
    for name, expr, dur, sev, summ, *kind in RULES:
        lb = {"severity": sev, **({"kind": kind[0]} if kind else {})}
        rs.append({"alert": name, "expr": expr, "for": dur, "labels": lb, "annotations": {"summary": summ}})
    return "# labkit 이 만듦\n" + json.dumps({"groups": [{"name": "labkit", "rules": rs}]}, ensure_ascii=False, indent=1)


DATASOURCE = f"""apiVersion: 1
datasources:
  - name: labkit
    uid: labkit-prom
    type: prometheus
    access: proxy
    url: http://127.0.0.1:{PROM_PORT}
    isDefault: true
    jsonData: {{timeInterval: 30s}}
"""

DASH_PROVIDER = """apiVersion: 1
providers:
  - name: labkit
    folder: labkit
    type: file
    disableDeletion: true
    allowUiUpdates: false
    options: {path: /etc/grafana/dashboards}
"""


def _panel(pid, title, kind, expr, x, y, w, h, legend="", unit=None, extra=None):
    p = {"id": pid, "title": title, "type": kind, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "datasource": {"type": "prometheus", "uid": "labkit-prom"},
         "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": l}
                     for i, (e, l) in enumerate(expr if isinstance(expr, list) else [(expr, legend)])],
         "fieldConfig": {"defaults": {}, "overrides": []}, "options": {}}
    if unit:
        p["fieldConfig"]["defaults"]["unit"] = unit
    if extra:
        for k, v in extra.items():
            p.setdefault(k, {}).update(v) if isinstance(v, dict) else p.__setitem__(k, v)
    return p


def dashboard():
    sel = 'fabric=~"$fabric"'
    stat = {"options": {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "background", "graphMode": "none"}}
    panels = [
        _panel(1, "장비 응답", "stat", f"sum(labkit_device_up{{{sel}}})", 0, 0, 4, 4, extra=stat),
        _panel(2, "장비 수", "stat", f"count(labkit_device_up{{{sel}}})", 4, 0, 4, 4, extra=stat),
        _panel(3, "BGP 세션 (언더레이)", "stat", f'sum(labkit_bgp_session_up{{{sel},afi="ipv4"}})', 8, 0, 4, 4, extra=stat),
        _panel(4, "EVPN 세션", "stat", f'sum(labkit_bgp_session_up{{{sel},afi="evpn"}})', 12, 0, 4, 4, extra=stat),
        _panel(5, "패브릭 링크 다운", "stat", f'count(labkit_interface_oper_up{{{sel},kind="fabric"}} == 0) or vector(0)',
               16, 0, 4, 4, extra=stat),
        _panel(6, "의도와 다른 장비", "stat", f"count(labkit_compliance_ok{{{sel}}} == 0) or vector(0)", 20, 0, 4, 4, extra=stat),
        _panel(7, "패브릭 링크 트래픽 (받음)", "timeseries",
               f'rate(labkit_interface_in_octets_total{{{sel},kind="fabric"}}[2m]) * 8', 0, 4, 12, 8,
               "{{device}} {{interface}}", "bps"),
        _panel(8, "호스트 포트 트래픽 (받음)", "timeseries",
               f'rate(labkit_interface_in_octets_total{{{sel},kind="host"}}[2m]) * 8', 12, 4, 12, 8,
               "{{device}} {{interface}} ({{peer}})", "bps"),
        _panel(9, "BGP 세션", "state-timeline", f"labkit_bgp_session_up{{{sel}}}", 0, 12, 24, 8,
               "{{device}} → {{peer_name}} {{afi}}",
               extra={"fieldConfig": {"defaults": {"mappings": [{"type": "value", "options": {
                   "0": {"text": "down", "color": "red"}, "1": {"text": "up", "color": "green"}}}]}}}),
        _panel(10, "CPU", "timeseries", f"labkit_cpu_used_percent{{{sel}}}", 0, 20, 12, 7, "{{device}}", "percent"),
        _panel(11, "메모리", "timeseries", f"labkit_memory_used_percent{{{sel}}}", 12, 20, 12, 7, "{{device}}", "percent"),
        _panel(12, "장비 읽는 시간", "timeseries", f"labkit_poll_duration_seconds{{{sel}}}", 0, 27, 24, 6, "{{device}}", "s"),
        _panel(13, "실시간 포트 트래픽 — gNMI 10초 (받음)", "timeseries",
               f'rate(gnmi_interfaces_interface_state_counters_in_octets{{{sel}}}[30s]) * 8', 0, 33, 12, 8,
               "{{device}} {{interface}}", "bps"),
        _panel(14, "실시간 포트 트래픽 — gNMI 10초 (보냄)", "timeseries",
               f'rate(gnmi_interfaces_interface_state_counters_out_octets{{{sel}}}[30s]) * 8', 12, 33, 12, 8,
               "{{device}} {{interface}}", "bps"),
        _panel(15, "gNMI 수신 장비", "stat",
               f'count(count by (device) (gnmi_interfaces_interface_state_counters_in_octets{{{sel}}})) or vector(0)',
               0, 41, 6, 4, extra=stat),
        _panel(16, "포트 에러 · 폐기 (gNMI)", "timeseries",
               [(f'increase(gnmi_interfaces_interface_state_counters_in_errors{{{sel}}}[5m])', "{{device}} {{interface}} 에러"),
                (f'increase(gnmi_interfaces_interface_state_counters_in_discards{{{sel}}}[5m])', "{{device}} {{interface}} 폐기")],
               6, 41, 18, 4),
    ]
    return {"uid": "labkit-fabric", "title": "패브릭", "tags": ["labkit"], "timezone": "browser", "editable": False,
            "refresh": "30s", "time": {"from": "now-1h", "to": "now"}, "schemaVersion": 39, "panels": panels,
            "templating": {"list": [{"name": "fabric", "label": "패브릭", "type": "query",
                                     "datasource": {"type": "prometheus", "uid": "labkit-prom"},
                                     "query": "label_values(labkit_device_up, fabric)", "refresh": 2,
                                     "includeAll": True, "multi": True, "current": {"text": "All", "value": "$__all"}}]}}


def files():
    return {
        "prometheus/prometheus.yml": PROM_YML,
        "prometheus/rules.yml": rules_yml(),
        "grafana/provisioning/datasources/labkit.yml": DATASOURCE,
        "grafana/provisioning/dashboards/labkit.yml": DASH_PROVIDER,
        "grafana/dashboards/fabric.json": json.dumps(dashboard(), ensure_ascii=False, indent=1),
        "gnmic/gnmic.yml": GNMIC_YML,
    }


def containers():
    gf_env = {
        "GF_SERVER_HTTP_ADDR": "127.0.0.1", "GF_SERVER_HTTP_PORT": str(GRAFANA_PORT),
        "GF_SERVER_ROOT_URL": "%(protocol)s://%(domain)s/grafana/", "GF_SERVER_SERVE_FROM_SUB_PATH": "true",
        "GF_AUTH_ANONYMOUS_ENABLED": "true", "GF_AUTH_ANONYMOUS_ORG_ROLE": "Viewer",
        "GF_AUTH_DISABLE_LOGIN_FORM": "true", "GF_SERVER_ENABLE_GZIP": "true", "GF_SECURITY_ALLOW_EMBEDDING": "true",
        "GF_LIVE_MAX_CONNECTIONS": "0", "GF_ANALYTICS_REPORTING_ENABLED": "false",
        "GF_ANALYTICS_CHECK_FOR_UPDATES": "false", "GF_PLUGINS_PLUGIN_ADMIN_ENABLED": "false",
        "GF_NEWS_NEWS_FEED_ENABLED": "false", "GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH": "/etc/grafana/dashboards/fabric.json",
    }
    return {
        "labkit-prometheus": ["--network", "host", "-v", f"{ROOT}/prometheus:/etc/prometheus:ro", "-v", "labkit-prom:/prometheus",
                              f"{REG}/{PROM_IMAGE}", "--config.file=/etc/prometheus/prometheus.yml",
                              "--storage.tsdb.retention.time=15d", f"--web.listen-address=127.0.0.1:{PROM_PORT}",
                              "--web.enable-lifecycle"],
        "labkit-grafana": ["--network", "host", *sum((["-e", f"{k}={v}"] for k, v in gf_env.items()), []),
                           "-v", f"{ROOT}/grafana/provisioning:/etc/grafana/provisioning:ro",
                           "-v", f"{ROOT}/grafana/dashboards:/etc/grafana/dashboards:ro",
                           "-v", "labkit-grafana:/var/lib/grafana", f"{REG}/{GRAFANA_IMAGE}"],
        "labkit-gnmic": ["--network", "host", "-v", f"{ROOT}/gnmic:/etc/labkit-gnmic:ro", f"{REG}/{GNMIC_IMAGE}",
                         "--config", "/etc/labkit-gnmic/gnmic.yml", "subscribe"],   # /app 은 이미지의 실행 파일 자리
    }


def _sh(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def heal_future(log=print, now=None, slack=600):
    """Prometheus 가 시계가 틀린 때(미래) 데이터를 저장했으면 그 뒤 수집을 모두 버린다 ('out of bounds').
    저장된 마지막 시각이 지금보다 10분 넘게 앞이면 컨테이너와 데이터를 지우고 새로 띄운다 (뒤 루프가 다시 만듦)"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PROM_PORT}/api/v1/status/tsdb", timeout=5) as r:
            mx = json.load(r)["data"]["headStats"]["maxTime"] / 1000
    except Exception:
        return False
    now = time.time() if now is None else now
    if mx <= now + slack:
        return False
    log(f"labkit-prometheus: 저장된 마지막 시각이 {int((mx - now) / 60)}분 앞섬 (시계가 틀린 때 데이터) → 데이터 비우고 다시 시작")
    _sh("docker", "rm", "-f", "labkit-prometheus")
    _sh("docker", "volume", "rm", "labkit-prom")
    return True


def install(root=ROOT, log=print):
    changed = False
    for rel, body in files().items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists() or p.read_text() != body:
            p.write_text(body)
            p.chmod(0o644)
            changed = True
    g = Path(root) / "gnmic"                 # 대상 목록은 labkit-monitor(labkit 계정)가 씀
    if not (g / "targets.yml").exists():
        (g / "targets.yml").write_text("{}\n")
    try:
        import pwd
        u = pwd.getpwnam("labkit")
        for x in (g, g / "targets.yml"):
            os.chown(x, u.pw_uid, u.pw_gid)
        (g / "targets.yml").chmod(0o600)
    except (KeyError, PermissionError):
        pass
    heal_future(log)
    for name, args in containers().items():
        # 실행 인자(이미지·환경 변수·볼륨)의 해시를 라벨로 붙여, 설정이 바뀌면 컨테이너를 다시 만든다
        conf = GNMIC_YML if name == "labkit-gnmic" else ""        # gnmic 은 설정을 다시 읽지 않음 → 바뀌면 다시 만듦
        h = hashlib.sha256((json.dumps(args) + conf).encode()).hexdigest()[:12]
        cur = _sh("docker", "inspect", "-f", '{{index .Config.Labels "labkit.args"}} {{.State.Running}}', name).stdout.split()
        if cur == [h, "true"]:
            continue
        _sh("docker", "rm", "-f", name)
        r = _sh("docker", "run", "-d", "--name", name, "--restart=always", "--label", f"labkit.args={h}",
                "--log-opt", "max-size=5m", "--log-opt", "max-file=2", *args)
        log(f"{name}: {'켬' if r.returncode == 0 else '실패 ' + r.stderr.strip()[-300:]}")
    if changed:
        _sh("curl", "-s", "-X", "POST", f"http://127.0.0.1:{PROM_PORT}/-/reload")
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser(prog="labkit-monstack")
    ap.add_argument("cmd", choices=["install", "files"])
    a = ap.parse_args(argv)
    if a.cmd == "files":
        for k, v in files().items():
            print(f"==> {k}\n{v}")
        return
    install()


if __name__ == "__main__":
    main()
