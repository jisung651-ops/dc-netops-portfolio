pkill -f /tmp/l8_listen.py
for n in web db fw; do ip netns del ep-$n 2>/dev/null; done
ip link del l8v221 2>/dev/null; ip link del l8v220 2>/dev/null
echo "netns: $(ip netns list | wc -l)  links: $(ip -o link | grep -cE 'l8v|mvdb|mvfw')"
ping -c2 -W2 -I eth1 10.2.210.1 | grep transmitted
