sysctl -qw net.ipv4.ip_forward=1
ip link set eth3 mtu 9000
ip link add tn-mh type vrf table 1001
ip link set tn-mh up
ip link add br100 type bridge
ip link set br100 address 00:00:5e:00:01:01
ip link set br100 master tn-mh
ip link add vx100 type vxlan id 10100 local 10.250.255.4 dstport 4789 nolearning
ip link set vx100 master br100
bridge link set dev vx100 learning off
ip link set vx100 up
ip link set br100 up
ip addr add 10.10.100.1/24 dev br100
ip link set eth1 master br100
ip link set eth1 up
ip link add br200 type bridge
ip link set br200 address 00:00:5e:00:01:01
ip link set br200 master tn-mh
ip link add vx200 type vxlan id 10200 local 10.250.255.4 dstport 4789 nolearning
ip link set vx200 master br200
bridge link set dev vx200 learning off
ip link set vx200 up
ip link set br200 up
ip addr add 10.10.200.1/24 dev br200
ip link set eth2 master br200
ip link set eth2 up
ip link add br900 type bridge
ip link set br900 address 02:00:00:00:09:04
ip link set br900 master tn-mh
ip link add vx900 type vxlan id 50900 local 10.250.255.4 dstport 4789 nolearning
ip link set vx900 master br900
bridge link set dev vx900 learning off
ip link set vx900 up
ip link set br900 up
