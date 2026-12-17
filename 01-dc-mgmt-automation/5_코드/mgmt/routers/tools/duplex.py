import sys
a=[int(x) for x in sys.argv[1:]]; sys.argv=[sys.argv[0],'x','0','/dev/null']
exec(open('push.py').read().split("name,port,cfg=")[0])
for p in a:
    c=Con(p); c.send(''); c.until(r'#\s*$',60)
    c.send('configure terminal'); c.read(0.6)
    for i in range(4):
        c.send(f'interface Ethernet0/{i}'); c.read(0.4); c.send('duplex full'); c.read(0.4)
    c.send('end'); c.read(0.6); c.send('write memory'); c.until(r'\[OK\]',30,False)
    print(p,'duplex full + saved')
