#!/usr/bin/env python
"""8-16 SONiC 가상 스위치(docker-sonic-vs, 공식 빌드)에 lab8 리프 ACL — 실제로 집행하나?

서버 A docker.   sv-h1 (web 10.10.100.11) ─ eth1=Ethernet0 ┐
                                                      sonic-vs (L3, SVI 대신 라우티드 포트)
                 sv-h2 (db  10.10.200.12) ─ eth2=Ethernet4 ┘
연결 방식은 sonic-swss 시험(conftest)과 같다: 빈 컨테이너 sv-sw 의 netns 에 eth1·eth2 를 만들고
sonic-vs 를 --network container:sv-sw 로 붙인다 (sv-sw 에 eth0 이 있어야 함: start.sh 가 시스템 MAC 을 eth0 에서 읽음). 설정은 CONFIG_DB(redis 4)에 직접.

사용: python sonic/sv.py up | acl | down      (맥에서 실행)
결과: ../out/sonic.md
"""
import base64
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(LAB8, "lib"))
sys.path.insert(0, os.path.join(LAB8, "evpn_mh"))
from mh import run, probes  # noqa: E402

IMG = "docker-sonic-vs:latest"
HOSTS = {"sv-h1": ("eth1", "Ethernet0", "10.10.100.11/24", "10.10.100.1"),
         "sv-h2": ("eth2", "Ethernet4", "10.10.200.12/24", "10.10.200.1")}


def down_script():
    return """
docker rm -f sv-vs sv-sw >/dev/null 2>&1
for n in sv-h1 sv-h2 sv-sw; do ip netns del $n 2>/dev/null; done
docker ps -a --format '{{.Names}}' | grep -c '^sv-' || true
"""


def up_script():
    s = [down_script(),
         "docker image inspect " + IMG + " >/dev/null 2>&1 || (zcat /home/ubuntu/l8sonic/docker-sonic-vs.gz | docker load | tail -1)",
         "docker image inspect alpine:3 >/dev/null 2>&1 || docker pull -q alpine:3",
         "docker run -d --name sv-sw --privileged alpine:3 sleep infinity >/dev/null",
         "PID=$(docker inspect -f '{{.State.Pid}}' sv-sw); mkdir -p /var/run/netns; ln -sf /proc/$PID/ns/net /var/run/netns/sv-sw"]
    for h, (eth, _p, ip, gw) in HOSTS.items():
        s += [f"ip netns add {h}; ip -n {h} link set lo up",
              f"ip link add {h}x type veth peer name {h}y",
              f"ip link set {h}x netns sv-sw; ip -n sv-sw link set {h}x name {eth}; ip -n sv-sw link set {eth} up",
              f"ip link set {h}y netns {h}; ip -n {h} link set {h}y name e0; ip -n {h} link set e0 up",
              f"ip -n {h} addr add {ip} dev e0; ip -n {h} route add default via {gw}",
              # vslib 는 패킷을 사용자 공간에서 넘김 → 체크섬 미완성(오프로드) TCP 는 버려짐. 양쪽 tx 오프로드 끔 (실측)
              f"ip netns exec {h} ethtool -K e0 tx off >/dev/null; ip netns exec sv-sw ethtool -K {eth} tx off >/dev/null"]
    # mh.probes() 가 mh-h1/mh-h2 이름을 쓰므로 같은 이름의 링크로 연결
    s += ["ln -sf /var/run/netns/sv-h1 /var/run/netns/mh-h1; ln -sf /var/run/netns/sv-h2 /var/run/netns/mh-h2",
          f"docker run -d --name sv-vs --privileged --network container:sv-sw {IMG} >/dev/null",
          "for i in $(seq 1 60); do docker exec sv-vs redis-cli -n 0 hget PORT_TABLE:PortInitDone lanes >/dev/null 2>&1 && "
          "[ \"$(docker exec sv-vs redis-cli -n 0 exists PORT_TABLE:PortInitDone)\" = 1 ] && break; sleep 5; done",
          "echo \"PortInitDone=$(docker exec sv-vs redis-cli -n 0 exists PORT_TABLE:PortInitDone)\""]
    for h, (eth, port, ip, gw) in HOSTS.items():
        s += [f"docker exec sv-vs redis-cli -n 4 hset 'PORT|{port}' admin_status up >/dev/null",
              f"docker exec sv-vs redis-cli -n 4 hset 'INTERFACE|{port}' NULL NULL >/dev/null",
              f"docker exec sv-vs redis-cli -n 4 hset 'INTERFACE|{port}|{gw}/24' NULL NULL >/dev/null"]
    s += ["sleep 15", "docker exec sv-vs ip -br addr | grep -E 'Ethernet(0|4) '",
          "docker exec sv-vs redis-cli -n 1 keys 'ASIC_STATE:SAI_OBJECT_TYPE_ROUTER_INTERFACE:*' | wc -l | sed 's/^/ASIC 라우터 인터페이스 수 /'",
          "ip netns exec sv-h1 ping -c3 -W1 10.10.200.12 | grep -E 'transmitted'",
          "echo UP_DONE"]
    return "\n".join(s)


def acl_db():
    import compile as C
    import model as M
    import render_sonic as RS
    m = M.Model(os.path.join(LAB8, "evpn_mh", "policy", "aci_mh.yml"))
    web = RS.acl(C.leaf_rules(m, "TN-MH", "web", "MH-WEB"), "L8_TN_MH_WEB", ["Ethernet0"], "lab8 TN-MH web 리프 ACL")
    db = RS.acl(C.leaf_rules(m, "TN-MH", "db", "MH-DB"), "L8_TN_MH_DB", ["Ethernet4"], "lab8 TN-MH db 리프 ACL")
    return RS.merge(web, db)


def acl_script(apply=True):
    db = acl_db()
    with open(os.path.join(LAB8, "out", "sonic_acl.json"), "w") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)
    b = base64.b64encode(json.dumps(db).encode()).decode()
    clear = ("for k in $(docker exec sv-vs redis-cli -n 4 keys 'ACL_RULE|L8_*') $(docker exec sv-vs redis-cli -n 4 keys 'ACL_TABLE|L8_*'); "
             "do docker exec sv-vs redis-cli -n 4 del \"$k\" >/dev/null; done; sleep 5")
    if not apply:
        return clear
    return clear + f"""
echo {b} | base64 -d > /tmp/l8acl.json; docker cp /tmp/l8acl.json sv-vs:/tmp/l8acl.json
docker exec sv-vs sonic-cfggen -j /tmp/l8acl.json --write-to-db 2>&1 | tail -2
sleep 10
echo "CONFIG_DB 규칙 $(docker exec sv-vs redis-cli -n 4 keys 'ACL_RULE|L8_*' | wc -l)"
echo "ASIC_DB ACL 표 $(docker exec sv-vs redis-cli -n 1 keys 'ASIC_STATE:SAI_OBJECT_TYPE_ACL_TABLE:*' | wc -l) · 항목 $(docker exec sv-vs redis-cli -n 1 keys 'ASIC_STATE:SAI_OBJECT_TYPE_ACL_ENTRY:*' | wc -l)"
docker exec sv-vs redis-cli -n 6 keys 'ACL_RULE_TABLE*' | head -3
"""


def main():
    act = sys.argv[1] if len(sys.argv) > 1 else "up"
    if act == "up":
        run(up_script())
    elif act == "acl":
        print(run("echo '### ACL 없이'\n" + acl_script(False) + "\n" + probes(), quiet=True))
        print(run("echo '### lab8 리프 ACL (SONiC config_db)'\n" + acl_script(True) + "\n" + probes() +
                  "\necho '### orchagent 로그'; docker exec sv-vs sh -c \"grep -iE 'acl' /var/log/syslog | tail -5\"", quiet=True))
    elif act == "down":
        run(down_script() + "\nrm -f /var/run/netns/mh-h1 /var/run/netns/mh-h2")


if __name__ == "__main__":
    main()
