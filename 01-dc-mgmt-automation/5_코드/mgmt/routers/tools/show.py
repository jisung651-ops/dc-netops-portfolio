import sys,time
sys.argv=[sys.argv[0],'x',sys.argv[1],'/dev/null']+sys.argv[2:]
exec(open('push.py').read().split("name,port,cfg=")[0])
port=int(sys.argv[2]); cmds=sys.argv[4:]
c=Con(port); c.send(''); c.until(r'[\w\-]+[>#]\s*$',60)
c.send('terminal length 0'); c.read(1); c.buf=''
for x in cmds: c.send(x); c.read(6 if x.startswith('ping') else 2)
print(c.buf)
