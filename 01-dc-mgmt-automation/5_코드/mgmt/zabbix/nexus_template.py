#!/usr/bin/env python3
"""Nexus 9000v 보정 템플릿 만들기 — 공식 "Cisco Nexus 9000 Series by SNMP" 복사본 + 트래픽 카운터 보정

문제 (11/30 B-SP-1 확인): N9Kv 가상 이미지는 SNMP 64비트 카운터(ifHCInOctets/ifHCOutOctets)에
  실제 바이트 수를 위쪽 32비트에 넣어 보낸다 (값 ÷ 2^32 = 실제 값, 나머지 항상 0. 32비트 ifInOctets 는 0).
  → Zabbix 가 1Gbps 링크에서 수 Tbps 로 계산 → "High bandwidth usage (>90%)" 잘못된 경고가 포트마다 뜸.
  mgmt0·loopback 등은 카운터가 정상 (ifHCInOctets ≈ ifInOctets) → 앞면 Ethernet 포트만 보정해야 함.
  12/01: port-channel 도 같음 (A-NEW-LF-1 port-channel500 ifHCInOctets = 7705643 × 2^32, 나머지 0)
  → 피어링크마다 "High bandwidth usage" 가 뜸. 보정 대상을 Ethernet + port-channel 로 넓힘.
고침: 복사본 "Cisco Nexus 9000v by SNMP" 의 트래픽 항목(net.if.in/out) 전처리 맨 앞에 배율 {$IF.HC.SCALE:"{#IFNAME}"}.
  템플릿 매크로 {$IF.HC.SCALE}=1, {$IF.HC.SCALE:regex:"^Ethernet"}=2^-32 → Ethernet 만 ÷2^32.
  공식 템플릿은 그대로 둔다. 실장비 Nexus 라면 공식 템플릿을 써야 한다.
잡음 (12/01): N9Kv 가상 링크는 부팅·CPU 제한 때마다 속도 값이 바뀌어 "Ethernet has changed to lower speed" 가 포트마다 뜸
  → 복사본의 그 트리거 원형만 끔 (실장비 의미 있는 경고라 공식 템플릿은 그대로).
잡음 (12/01): N9Kv 메모리 풀 22.1 은 캐시까지 '사용'으로 셈 → 늘 93~98% "High memory utilization".
  실제 사용은 풀 48.1 (장비 show system resources 와 같음, 63~73%). 복사본 메모리 발견 규칙에 필터를 넣어
  {#SNMPINDEX} 가 {$MEMORY.POOL.NOT_MATCHES}(=^22\\.1$) 이면 발견 안 함 → 항목·트리거가 아예 안 생김 (새 장비 포함)
한계: 실제 누적이 포트당 4GB(2^32 바이트)를 넘으면 값이 넘어감 — 실습 트래픽에서는 해당 없음.

사용 (맥에서):
  ZBX_URL=http://10.99.34.111/zabbix ZBX_USER=Admin ZBX_PASSWORD=CHANGE_ME python nexus_template.py
  → 템플릿이 없으면 만들고, 공식 템플릿이 붙은 호스트를 복사본으로 바꿔 붙임 (옛 항목은 정리, 이력 사라짐)
"""
import json, os, sys, uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from register import Api   # noqa: E402

SRC = 'Cisco Nexus 9000 Series by SNMP'
DST = 'Cisco Nexus 9000v by SNMP'
FIX_KEYS = ('net.if.in[{#SNMPINDEX}]', 'net.if.out[{#SNMPINDEX}]')
SCALE = '2.3283064365386963E-10'          # 1 / 2^32
STEP = '{$IF.HC.SCALE:"{#IFNAME}"}'
MACROS = {'{$IF.HC.SCALE}': ('1', 'N9Kv 트래픽 카운터 배율 (기본 1 = 보정 안 함)'),
          '{$IF.HC.SCALE:regex:"^(Ethernet|port-channel)"}': (SCALE, 'N9Kv Ethernet·port-channel 은 64비트 카운터가 2^32 배로 옴 → ÷2^32 (11/30, port-channel 12/01)')}


def new_uuids(o):
    if isinstance(o, dict):
        return {k: (uuid.uuid4().hex if k == 'uuid' else new_uuids(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [new_uuids(x) for x in o]
    return o


def build(api):
    src = api.call('template.get', {'filter': {'host': [SRC]}, 'output': ['templateid']})
    if not src:
        sys.exit(f'공식 템플릿 없음: {SRC}')
    raw = api.call('configuration.export', {'format': 'json', 'options': {'templates': [src[0]['templateid']]}})
    doc = json.loads(raw.replace(SRC, DST))                     # 이름·트리거 식·그래프의 템플릿 이름까지
    doc = new_uuids(doc)                                        # UUID 가 같으면 공식 템플릿을 덮어씀 → 전부 새로
    t = doc['zabbix_export']['templates'][0]
    t['description'] = (f'{SRC} 복사본 — N9Kv 가상 이미지 SNMP 64비트 트래픽 카운터 보정(× 2^-32). '
                        '실장비에는 공식 템플릿 사용. mgmt/zabbix/nexus_template.py 로 생성 (11/30)\n\n' + t.get('description', ''))
    fixed = 0
    for rule in t.get('discovery_rules', []):
        for p in rule.get('item_prototypes', []):
            if p['key'] in FIX_KEYS:
                p.setdefault('preprocessing', []).insert(0, {'type': 'MULTIPLIER', 'parameters': [STEP]})
                fixed += 1
    if fixed != len(FIX_KEYS):
        sys.exit(f'트래픽 항목을 {fixed}개만 찾음 (예상 {len(FIX_KEYS)}) — 공식 템플릿 구조가 바뀐 것 같음, 확인 필요')
    rules = {k: {'createMissing': True, 'updateExisting': True} for k in
             ('templates', 'items', 'discoveryRules', 'triggers', 'graphs', 'valueMaps', 'templateDashboards')}
    rules['template_groups'] = {'createMissing': True}
    api.call('configuration.import', {'format': 'json', 'source': json.dumps(doc), 'rules': rules})
    print(f'만듦: {DST} (트래픽 항목 {fixed}개 보정)')


def is_fix(step):
    """우리가 넣은 보정 단계인지 (Zabbix 가 숫자를 줄여 저장하므로 숫자로 비교)"""
    if step['type'] != '1':
        return False
    if 'IF.HC.SCALE' in step['params']:
        return True
    try:
        return abs(float(step['params']) - float(SCALE)) < 1e-15
    except ValueError:
        return False


def ensure_fix(api):
    """이미 있는 복사본도 지금 규칙(매크로 + 전처리 첫 단계)으로 맞춤 — 다시 실행해도 됨"""
    tid = api.call('template.get', {'filter': {'host': [DST]}, 'output': ['templateid']})[0]['templateid']
    cur = {m['macro']: m for m in api.call('usermacro.get', {'hostids': tid, 'output': 'extend'})}
    old = [m['hostmacroid'] for k, m in cur.items() if k.startswith('{$IF.HC.SCALE:') and k not in MACROS]
    if old:                                                     # 예전 규칙 매크로 (예: ^Ethernet 만) 정리
        api.call('usermacro.delete', old)
    for k, (v, d) in MACROS.items():
        if k in cur:
            if cur[k]['value'] != v:
                api.call('usermacro.update', {'hostmacroid': cur[k]['hostmacroid'], 'value': v, 'description': d})
        else:
            api.call('usermacro.create', {'hostid': tid, 'macro': k, 'value': v, 'description': d})
    n = 0
    for p in api.call('itemprototype.get', {'templateids': tid, 'output': ['itemid', 'key_'], 'selectPreprocessing': 'extend',
                                            'filter': {'key_': list(FIX_KEYS)}}):
        steps = [{'type': x['type'], 'params': x['params'], 'error_handler': x['error_handler'],
                  'error_handler_params': x['error_handler_params']} for x in p['preprocessing']]
        while steps and is_fix(steps[0]):                      # 예전 보정 단계(들) 제거 후 하나만 다시 넣음
            steps = steps[1:]
        steps.insert(0, {'type': '1', 'params': STEP, 'error_handler': '0', 'error_handler_params': ''})
        api.call('itemprototype.update', {'itemid': p['itemid'], 'preprocessing': steps})
        n += 1
    print(f'보정 확인: 매크로 {len(MACROS)}개, 트래픽 항목 {n}개 → 첫 단계 {STEP}')


QUIET = 'changed to lower speed'


def ensure_quiet(api):
    """N9Kv 잡음 트리거(속도 낮아짐) 원형 끄기 — 다시 실행해도 됨"""
    tid = api.call('template.get', {'filter': {'host': [DST]}, 'output': ['templateid']})[0]['templateid']
    tps = [t for t in api.call('triggerprototype.get', {'templateids': tid, 'output': ['triggerid', 'description', 'status']})
           if QUIET in t['description']]
    for t in tps:
        if t['status'] != '1':
            api.call('triggerprototype.update', {'triggerid': t['triggerid'], 'status': 1})
    # 원형을 꺼도 이미 만들어진(발견된) 트리거는 켜진 채 남음 → 장비 쪽 트리거도 끔 (12/01)
    hosts = [h['hostid'] for h in api.call('template.get', {'templateids': tid, 'selectHosts': ['hostid']})[0]['hosts']]
    made = [t for t in api.call('trigger.get', {'hostids': hosts, 'search': {'description': QUIET}, 'filter': {'status': 0},
                                                'output': ['triggerid']})] if hosts else []
    for t in made:
        api.call('trigger.update', {'triggerid': t['triggerid'], 'status': 1})
    print(f'잡음 트리거 끔: 원형 {len(tps)}개, 장비 트리거 {len(made)}개 ({QUIET})')


MEM_RULE = 'memory.discovery'
MEM_MACRO = '{$MEMORY.POOL.NOT_MATCHES}'
MEM_SKIP = r'^22\.1$'


def ensure_mem_filter(api):
    """메모리 풀 22.1(캐시 포함) 발견 안 함 — 다시 실행해도 됨 (12/01)"""
    tid = api.call('template.get', {'filter': {'host': [DST]}, 'output': ['templateid']})[0]['templateid']
    cur = api.call('usermacro.get', {'hostids': tid, 'filter': {'macro': MEM_MACRO}, 'output': ['hostmacroid', 'value']})
    desc = 'N9Kv 메모리 풀 22.1 은 캐시 포함이라 늘 95% 안팎 → 발견 안 함. 실제 사용은 48.1 (12/01)'
    if not cur:
        api.call('usermacro.create', {'hostid': tid, 'macro': MEM_MACRO, 'value': MEM_SKIP, 'description': desc})
    elif cur[0]['value'] != MEM_SKIP:
        api.call('usermacro.update', {'hostmacroid': cur[0]['hostmacroid'], 'value': MEM_SKIP})
    r = api.call('discoveryrule.get', {'templateids': tid, 'filter': {'key_': MEM_RULE}, 'output': ['itemid']})
    if not r:
        sys.exit(f'메모리 발견 규칙 없음: {MEM_RULE} — 공식 템플릿 구조가 바뀐 것 같음, 확인 필요')
    # operator 9 = 정규식과 맞지 않을 때만 발견. 사라진 항목은 규칙 기본값대로 바로 비활성(7일 뒤 삭제)
    api.call('discoveryrule.update', {'itemid': r[0]['itemid'], 'filter': {'evaltype': 0, 'conditions': [
        {'macro': '{#SNMPINDEX}', 'value': MEM_MACRO, 'operator': 9}]}})
    print(f'메모리 발견 필터: {{#SNMPINDEX}} 가 {MEM_SKIP} 이면 제외')


def relink(api):
    s = api.call('template.get', {'filter': {'host': [SRC]}, 'output': ['templateid'], 'selectHosts': ['hostid', 'host']})[0]
    d = api.call('template.get', {'filter': {'host': [DST]}, 'output': ['templateid']})[0]
    for h in s['hosts']:
        cur = api.call('host.get', {'hostids': h['hostid'], 'output': ['hostid'], 'selectParentTemplates': ['templateid']})[0]
        keep = [{'templateid': x['templateid']} for x in cur['parentTemplates'] if x['templateid'] != s['templateid']]
        api.call('host.update', {'hostid': h['hostid'], 'templates': keep + [{'templateid': d['templateid']}],
                                 'templates_clear': [{'templateid': s['templateid']}]})
        print(f"바꿔 붙임: {h['host']}  {SRC} → {DST}")
    if not s['hosts']:
        print('공식 템플릿이 붙은 호스트 없음')


def main():
    env = os.environ
    miss = [k for k in ('ZBX_URL', 'ZBX_USER', 'ZBX_PASSWORD') if not env.get(k)]
    if miss:
        sys.exit('환경 변수 필요: ' + ', '.join(miss))
    api = Api(env['ZBX_URL'], env['ZBX_USER'], env['ZBX_PASSWORD'])
    if api.call('template.get', {'filter': {'host': [DST]}, 'output': ['templateid']}):
        print(f'이미 있음: {DST}')
    else:
        build(api)
    ensure_fix(api)
    ensure_quiet(api)
    ensure_mem_filter(api)
    relink(api)


if __name__ == '__main__':
    main()
