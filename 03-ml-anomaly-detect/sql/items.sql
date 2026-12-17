SELECT i.itemid, h.host, i.key_, i.name, i.value_type
FROM items i JOIN hosts h ON h.hostid=i.hostid
WHERE h.status=0 AND i.status=0 AND h.host NOT LIKE 'MGMT-SRV%' AND h.host NOT IN ('Zabbix server','MFO') AND (
 ((i.key_ LIKE 'net.if.in[%' OR i.key_ LIKE 'net.if.out[%' OR i.key_ LIKE 'net.if.in.errors[%' OR i.key_ LIKE 'net.if.out.errors[%'
   OR i.key_ LIKE 'net.if.in.discards[%' OR i.key_ LIKE 'net.if.out.discards[%' OR i.key_ LIKE 'net.if.status[%')
   AND i.name LIKE 'Interface %(%' AND i.name NOT LIKE '%UNUSED%' AND i.name NOT LIKE '%(mgmt%' AND i.name NOT LIKE '%Loopback%')
 OR i.key_ LIKE 'mfo.bgp.peer.state[%'
 OR i.key_ IN ('icmppingsec','icmppingloss','mfo.overlay.nve.peers','mfo.underlay.ospf.full','mfo.overlay.evpn.up','mfo.overlay.vni.down')
 OR i.key_ LIKE 'system.cpu.util%');
