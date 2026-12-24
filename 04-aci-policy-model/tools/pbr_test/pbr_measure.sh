P=$(docker inspect -f '{{.State.Pid}}' docker34)
FW="nsenter --net=/proc/$P/root/run/netns/ep-fw"
$FW iptables -F FORWARD; $FW iptables -Z
$FW iptables -A FORWARD -d 10.2.221.11 -p tcp --dport 3306 -m comment --comment l8-pbr-seen
OK=0; for i in 1 2 3 4 5; do docker exec docker34 ip netns exec ep-web python3 -c "import socket; socket.create_connection(('10.2.221.11',3306),timeout=2).close()" 2>/dev/null && OK=$((OK+1)); done
echo "tcp/3306 연결 성공 $OK/5"
$FW iptables -L FORWARD -v -n -x | awk '/l8-pbr-seen/{print "방화벽 netns 통과 패킷:", $1}'
