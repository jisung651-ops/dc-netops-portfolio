#!/usr/bin/env python3
"""BGP 이웃 감시 템플릿 "MFO BGP peers by SNMP" 만들기 (12/01) — 표준 BGP4-MIB, Nexus·Arista·IOS 공통

왜: Zabbix 7.0 의 Nexus·Arista·IOS 공식 템플릿에는 BGP 항목이 없음. 메일 알림 "BGP 이웃 끊김"(관제_감시항목 4장)을 위해 만듦.
확인 (12/01 Site B): N9Kv·vEOS·IOL 모두 BGP4-MIB bgpPeerState 에 응답. 이웃 = 언더레이·EVPN(루프백) 세션 모두 보임.
  CSR1000v DCI 는 표가 비어 있음 (BGP 미설정 또는 VRF 안 — VRF 안 BGP 는 BGP4-MIB 에 안 나옴)
구성
  발견 규칙   bgpPeerTable (.15.3.1) — 상태·상대 AS·관리 상태. 관리상 꺼 둔(shutdown) 이웃은 뺌. 10분마다
  항목        이웃별 상태 (1 idle … 6 established), 1분마다
  트리거      "BGP peer <주소> (AS n) is not established" — 2번 연속 6 이 아니면. 이름에 BGP 가 들어 있어 메일 동작 조건에 걸림
사용 (맥에서): python bgp_template.py   (ZBX_URL·ZBX_USER·ZBX_PASSWORD 없으면 중앙 기본값)
  → 템플릿이 없으면 만들고, 있으면 내용을 맞춤. 호스트에 붙이는 건 register.py (zabbix.yml kinds)
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from register import Api   # noqa: E402

NAME = 'MFO BGP peers by SNMP'
GROUP = 'Templates/Network devices'
OID = '1.3.6.1.2.1.15.3.1'            # bgpPeerEntry: .2 state, .3 admin status, .9 remote AS
STATES = [('1', 'idle'), ('2', 'connect'), ('3', 'active'), ('4', 'opensent'), ('5', 'openconfirm'), ('6', 'established')]
RULE_KEY = 'mfo.bgp.peer.discovery'
ITEM_KEY = 'mfo.bgp.peer.state[{#SNMPINDEX}]'
TRIG = 'BGP peer {#SNMPINDEX} (AS {#BGP.REMOTE.AS}) is not established'


def main():
    e = os.environ
    api = Api(e.get('ZBX_URL', 'http://10.99.34.111/zabbix'), e.get('ZBX_USER', 'Admin'), e.get('ZBX_PASSWORD', 'CHANGE_ME'))
    g = api.call('templategroup.get', {'filter': {'name': [GROUP]}, 'output': ['groupid']})
    gid = g[0]['groupid'] if g else api.call('templategroup.create', {'name': GROUP})['groupids'][0]
    t = api.call('template.get', {'filter': {'host': [NAME]}, 'output': ['templateid']})
    if t:
        tid = t[0]['templateid']
        print(f'템플릿 있음: {NAME} ({tid}) — 내용 맞춤')
    else:
        tid = api.call('template.create', {'host': NAME, 'groups': [{'groupid': gid}],
                                           'description': 'BGP4-MIB 이웃 상태 (MFO, 12/01). bgp_template.py 가 만듦',
                                           'tags': [{'tag': 'class', 'value': 'network'}]})['templateids'][0]
        print(f'템플릿 만듦: {NAME} ({tid})')
    # 값 매핑
    vm = api.call('valuemap.get', {'hostids': tid, 'filter': {'name': ['BGP peer state']}, 'output': ['valuemapid']})
    mappings = [{'value': v, 'newvalue': n} for v, n in STATES]
    if vm:
        api.call('valuemap.update', {'valuemapid': vm[0]['valuemapid'], 'mappings': mappings})
        vmid = vm[0]['valuemapid']
    else:
        vmid = api.call('valuemap.create', {'hostid': tid, 'name': 'BGP peer state', 'mappings': mappings})['valuemapids'][0]
    # 발견 규칙
    rule = {'name': 'BGP 이웃 발견', 'type': 20, 'delay': '10m', 'lifetime_type': 0, 'lifetime': '1d',
            'snmp_oid': f'discovery[{{#BGP.STATE}},{OID}.2,{{#BGP.ADMIN}},{OID}.3,{{#BGP.REMOTE.AS}},{OID}.9]',
            'filter': {'evaltype': 0, 'conditions': [{'macro': '{#BGP.ADMIN}', 'value': '^2$', 'operator': 8}]},
            'description': 'bgpPeerTable. 관리상 켜진(admin start=2) 이웃만'}
    r = api.call('discoveryrule.get', {'hostids': tid, 'filter': {'key_': RULE_KEY}, 'output': ['itemid']})
    if r:
        rid = r[0]['itemid']
        api.call('discoveryrule.update', dict(rule, itemid=rid))
    else:
        rid = api.call('discoveryrule.create', dict(rule, hostid=tid, key_=RULE_KEY))['itemids'][0]
    # 항목 프로토타입
    item = {'name': 'BGP 이웃 {#SNMPINDEX} (AS {#BGP.REMOTE.AS}): 상태', 'type': 20, 'value_type': 3, 'delay': '1m',
            'snmp_oid': f'{OID}.2.{{#SNMPINDEX}}', 'valuemapid': vmid, 'history': '7d', 'trends': '30d',
            'tags': [{'tag': 'component', 'value': 'bgp'}, {'tag': 'bgp-peer', 'value': '{#SNMPINDEX}'}],
            'description': '1 idle · 2 connect · 3 active · 4 opensent · 5 openconfirm · 6 established'}
    ip = api.call('itemprototype.get', {'discoveryids': rid, 'filter': {'key_': ITEM_KEY}, 'output': ['itemid']})
    if ip:
        api.call('itemprototype.update', dict(item, itemid=ip[0]['itemid']))
    else:
        api.call('itemprototype.create', dict(item, hostid=tid, ruleid=rid, key_=ITEM_KEY))
    # 트리거 프로토타입 — 2번 연속 established 아님. 한 번이라도 6 이면 바로 해제
    trig = {'description': TRIG, 'priority': 4, 'manual_close': 0,
            'expression': f'max(/{NAME}/{ITEM_KEY},#2)<6',
            'comments': 'BGP 이웃이 Established 가 아님 (2분 연속). 링크·상대 장비·설정 확인. 메일 알림 대상 (이름에 BGP)',
            'tags': [{'tag': 'scope', 'value': 'availability'}]}
    tp = api.call('triggerprototype.get', {'discoveryids': rid, 'filter': {'description': TRIG}, 'output': ['triggerid']})
    if tp:
        api.call('triggerprototype.update', dict(trig, triggerid=tp[0]['triggerid']))
    else:
        api.call('triggerprototype.create', trig)
    print('발견 규칙·항목·트리거 준비 끝')


if __name__ == '__main__':
    main()
