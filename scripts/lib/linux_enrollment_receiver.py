"""Fixed receiver programs passed through the pinned SSH channel."""

HOST_CHECK = r"""
import os,sys,stat,resource,plistlib,json,subprocess
from pathlib import Path
def check(ok):
 if not ok:raise ValueError()
def main():
 resource.setrlimit(resource.RLIMIT_CORE,(0,0))
 os.umask(0o077)
 host,user,arch,ip,profile,org=sys.argv[1:]
 check(os.geteuid()==0 and os.environ.get("SUDO_USER")==user)
 check(os.uname().nodename.split('.')[0].lower()==host and os.uname().machine=={'arm64':'aarch64','amd64':'x86_64'}[arch])
 addrs=subprocess.run(['/usr/sbin/ip','-j','-4','addr','show','dev','tailscale0'],stdin=subprocess.DEVNULL,capture_output=True,timeout=3,check=True)
 check([a['local'] for d in json.loads(addrs.stdout) for a in d['addr_info']]==[ip])
 check(Path('/sys/class/tpm/tpm0/tpm_version_major').read_text().strip()=='2')
 check(not os.path.lexists('/usr/bin/warp-cli') and not os.path.lexists('/usr/bin/warp-svc'))
 parent=Path('/var/lib/cloudflare-warp')
 for d in (Path('/var'),Path('/var/lib')):
  info=d.lstat()
  check(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022)
"""

RECEIVE = (
    HOST_CHECK
    + r"""
 check(not os.path.lexists(parent))
 data=sys.stdin.buffer.read(65537)
 check(0<len(data)<=65536)
 obj=plistlib.loads(b'<plist version="1.0">'+data+b'</plist>')
 cfg=obj["configs"][0]
 for k in ('auth_client_id','auth_client_secret'):
  check(type(cfg[k])==str and cfg[k] and cfg[k].isprintable())
  del cfg[k]
 check(obj=={"organization_configs":{org:{"hardware_backed_registration":True}},"configs":[{"organization":org,"display_name":profile,"service_mode":"postureonly"}]})
 parent.mkdir(mode=0o700)
 file=parent/"mdm.xml"
 made=False
 try:
  check(parent.stat().st_gid==0 and parent.stat().st_uid==0 and stat.S_IMODE(parent.stat().st_mode)==0o700)
  fd=os.open(file,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_RDWR,0o600)
  made=True
  with os.fdopen(fd,'w+b') as f:
   s=os.fstat(fd)
   check(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_gid==0 and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600)
   check(f.write(data)==len(data))
   f.flush()
   os.fsync(fd)
   f.seek(0)
   check(f.read()==data and file.lstat().st_ino==s.st_ino)
 except BaseException:
  if made:file.unlink()
  parent.rmdir()
  raise
try:main()
except BaseException:sys.exit(2)
print('MDM_PRIVATE_OK')
"""
)


# Sent only over the pinned channel. Never open or restore the unknown file.
RECOVERY_RECEIVE = (
    HOST_CHECK
    + r"""
 check(sys.platform=="linux")
 check(not any(os.path.lexists(str(p/"warp-svc.service")) for p in
               map(Path,("/etc/systemd/system","/usr/lib/systemd/system","/run/systemd/system"))))
 packages=subprocess.run(["/usr/bin/dpkg-query","-W","-f=${Package}\n"],stdin=subprocess.DEVNULL,
                       capture_output=True,check=True,timeout=5)
 check(packages.stdout and not packages.stderr)
 check(not {b"cloudflare-mesh",b"cloudflare-warp"}.intersection(packages.stdout.splitlines()))
 meta=json.loads(sys.stdin.buffer.readline(2049))
 handoff(parent,org,profile,meta,sys.stdin.buffer.read(65537))
def metadata(directory):
 st=directory.lstat()
 check(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and stat.S_IMODE(st.st_mode)==0o700)
 check(os.listdir(directory)==["mdm.xml"])
 s=(directory/"mdm.xml").lstat()
 check(stat.S_ISREG(s.st_mode) and s.st_uid==s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o600)
 check(s.st_nlink==1 and st.st_dev==s.st_dev==directory.parent.lstat().st_dev)
 # A custody identifier, not a content hash or an assertion of provenance.
 return sha256(repr((st.st_dev,st.st_ino,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)).encode()).hexdigest()
def isolate(src,dst):
 import ctypes
 # RENAME_NOREPLACE on the directory. No exchange, copy, delete or undo.
 move=ctypes.CDLL(None,use_errno=True).renameat2
 check(move(-100,os.fsencode(src),-100,os.fsencode(dst),1)==0)
def sync_dir(path):
 fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
 try:os.fsync(fd)
 finally:os.close(fd)
def handoff(parent,org,profile,m,data):
 vault=parent.with_name("cloudflare-warp-quarantine-1")
 check(not os.path.lexists(parent.with_name("cloudflare-warp-recovery-1")))
 op=m["operation"]
 check(op in ("inspect","isolate","install","verify") and bool(data)==(op=="install"))
 custody=m["metadata"]
 if op in ("inspect","isolate"):
  check(not os.path.lexists(vault) and metadata(parent)==custody)
  if op=="inspect":return
  isolate(parent,vault)
  sync_dir(parent.parent)
  check(not os.path.lexists(parent) and metadata(vault)==custody)
  return
 check(metadata(vault)==custody)
 path=parent/"mdm.xml"
 if op=="install":
  check(0<len(data)<=65536 and sha256(data).hexdigest()==m["new_hash"])
  cfg=plistlib.loads(b'<plist version="1.0">'+data+b'</plist>')["configs"][0]
  client,secret=cfg["auth_client_id"],cfg["auth_client_secret"]
  check(all(type(x)==str and x and x.isprintable() and not x.isspace() for x in (client,secret)))
  check(sha256(client.encode()).hexdigest()==m["client_hash"]!=m["prior"])
  expected={"organization_configs":{org:{"hardware_backed_registration":True}},
            "configs":[{"organization":org,"display_name":profile,"service_mode":"postureonly",
                        "auth_client_id":client,"auth_client_secret":secret}]}
  xml=plistlib.dumps(expected,sort_keys=False)
  check(data==xml[xml.index(b"<dict>"):xml.rindex(b"</dict>")+7]+b"\n")
  parent.mkdir(mode=0o700)
  fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600)
  with os.fdopen(fd,"wb") as f:
   check(f.write(data)==len(data))
   f.flush()
   os.fsync(fd)
  sync_dir(parent)
  sync_dir(parent.parent)
 # Never open even an alias of the preserved inode.
 check(metadata(parent)!=custody and metadata(vault)==custody)
 saved=(vault/"mdm.xml").lstat()
 current=path.lstat()
 check(not os.path.samestat(saved,current))
 with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
  check(os.path.samestat(current,os.fstat(f.fileno())))
  check(sha256(f.read(65537)).hexdigest()==m["new_hash"])
 check(os.path.samestat(current,path.lstat()) and metadata(vault)==custody)
from hashlib import sha256
try:main()
except BaseException:sys.exit(2)
print("MDM_PRIVATE_OK")
"""
)
