set -e
cat > /tmp/l8_listen.py <<'PY'
import socket, sys, threading
def serve(p):
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("0.0.0.0", p)); s.listen(5)
    while True:
        c, _ = s.accept(); c.close()
for p in sys.argv[1:]:
    threading.Thread(target=serve, args=(int(p),), daemon=True).start()
threading.Event().wait()
PY
ip link add link eth1 name l8v220 type vlan id 220
ip link add link eth1 name l8v221 type vlan id 221
ip link set l8v221 up
ip link add mvdb link l8v221 type macvlan mode bridge
ip link add mvfw link l8v221 type macvlan mode bridge
for n in web db fw; do ip netns add ep-$n; ip -n ep-$n link set lo up; done
ip link set l8v220 netns ep-web; ip -n ep-web link set l8v220 name eth1
ip link set mvdb netns ep-db;    ip -n ep-db link set mvdb name eth1
ip link set mvfw netns ep-fw;    ip -n ep-fw link set mvfw name eth1
ip -n ep-web addr add 10.2.220.11/24 dev eth1; ip -n ep-web link set eth1 up; ip -n ep-web route add default via 10.2.220.1
ip -n ep-db  addr add 10.2.221.11/24 dev eth1; ip -n ep-db  link set eth1 up; ip -n ep-db  route add default via 10.2.221.1
ip -n ep-fw  addr add 10.2.221.50/24 dev eth1; ip -n ep-fw  link set eth1 up; ip -n ep-fw  route add default via 10.2.221.1
ip netns exec ep-fw sh -c 'echo 1 > /proc/sys/net/ipv4/ip_forward; echo 0 > /proc/sys/net/ipv4/conf/all/send_redirects; echo 0 > /proc/sys/net/ipv4/conf/eth1/send_redirects'
(ip netns exec ep-db nohup python3 /tmp/l8_listen.py 3306 >/dev/null 2>&1 &)
sleep 1
for n in web db fw; do ip netns exec ep-$n ping -c2 -W1 $(ip -n ep-$n route | awk '/default/{print $3}') >/dev/null 2>&1 && echo "$n gw ok"; done
