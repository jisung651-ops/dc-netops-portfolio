import socket, time, re, sys
IAC=255
def clean(b):
    out=bytearray(); i=0
    while i<len(b):
        if b[i]==IAC and i+1<len(b):
            i+= 3 if b[i+1] in (251,252,253,254) else 2; continue
        out.append(b[i]); i+=1
    return out.decode(errors='ignore')
class Con:
    def __init__(s,port):
        s.k=socket.create_connection(('10.99.34.150',port),10); s.k.settimeout(0.5); s.buf=''
    def read(s,t=1.0):
        end=time.time()+t; got=''
        while time.time()<end:
            try:
                d=s.k.recv(65535)
                if d: got+=clean(d)
            except socket.timeout: pass
        s.buf+=got; return got
    def send(s,x): s.k.sendall((x+'\r').encode())
    def until(s,pat,timeout=180,poke=True):
        end=time.time()+timeout; seen=''
        while time.time()<end:
            seen+=s.read(2)
            if re.search(pat,seen[-400:]): return seen
            if re.search(r'initial configuration dialog\? \[yes/no\]',seen[-300:]): s.send('no'); seen=''
            elif re.search(r'terminate autoinstall\? \[yes\]',seen[-200:]): s.send('yes'); seen=''
            elif poke and not seen.strip()[-1:]: s.send('')
            elif poke and re.search(r'RETURN to get started',seen[-200:]): s.send(''); seen=''
        raise TimeoutError(seen[-500:])
name,port,cfg=sys.argv[1],int(sys.argv[2]),sys.argv[3]
c=Con(port); c.send('')
c.until(r'[\w\-]+[>#]\s*$',timeout=300)
c.send('enable'); time.sleep(1); o=c.read(1)
if 'assword' in o: c.send('CHANGE_ME'); c.read(1)
c.send('terminal length 0'); c.read(1)
c.send('configure terminal'); c.until(r'\(config\)#\s*$',30,False)
for line in open(cfg):
    line=line.rstrip('\n')
    if not line.strip() or line.lstrip().startswith('!') or line.strip()=='end': continue
    c.send(line)
    c.read(4 if line.startswith('crypto key') else 0.3)
c.send('end'); c.until(r'#\s*$',30,False)
c.send('write memory'); c.until(r'\[OK\]',60,False); c.read(1)
errs=[l for l in c.buf.splitlines() if re.search(r'% (Invalid|Incomplete|Ambiguous)|^\s*\^',l)]
print(name,'done. errors:',errs or 'none')
