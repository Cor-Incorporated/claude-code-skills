"""One disabled service token for one pinned Linux client. Only called from the recipe dispatcher."""

import fcntl
import inspect
import json
import os
import plistlib
import re
import resource
import shlex
import stat
import subprocess
import time
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

RECIPE = "cloudflare-linux-enrollment"
# A separate, reviewed adoption must pin one owner decision here AND in the recipe.
RECOVERY_APPROVAL = None
RECOVERY_ACCEPTANCE = None
TARGET = "45f848fd881f11e49e0530e21c423b8b926199b814a04a0d899c8c31990d9c2a"
SCOPES = {
    "user:read",
    "account:read",
    "access-service-token.read",
    "access-service-token.write",
}


def require(ok):
    if not ok:
        raise ValueError("boundary")


def unique(pairs):
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def read_file(path):
    st = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(st.st_mode) and st.st_nlink == 1)
    require(st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o600 and st.st_size <= 16384)
    return path.read_bytes()


def contract(name, recipe):
    expected = dict(
        kind=RECIPE,
        names=["CF_LINUX_ENROLLMENT"],
        values=["enrollment_pair"],
        params=["node", "action"],
        destination="new-root-only-mdm",
        recovery_approval_sha256=RECOVERY_APPROVAL,
        recovery_acceptance_sha256=RECOVERY_ACCEPTANCE,
        target_sha256=TARGET,
        evidence=recipe["evidence"],
    )
    require(
        name == RECIPE
        and recipe == expected
        and isinstance(expected["evidence"], str)
        and expected["evidence"].startswith("https://developers.cloudflare.com/")
    )
    return expected


def target(run, argv):
    node, action = run.params["node"], run.params["action"]
    require(action in ("enroll", "close", "recover", "recover-close"))
    expected = contract(run.recipe_name, run.recipe)
    args = [
        "--recipe",
        RECIPE,
        expected["names"][0],
        run.repo,
        "--repo-dir",
        run.repo_dir,
        "--param",
        "node=" + node,
        "--param",
        "action=" + action,
    ]
    require(list(argv) == args + (["--dry-run"] if run.dry else []))
    path = Path(run.repo_dir) / "enrollment6-review-target.json"
    data = read_file(path)
    require(sha256(data).hexdigest() == TARGET)
    t = json.loads(data, object_pairs_hook=unique)
    require(
        t["version"] == 2
        and len(t["hosts"]) == 5
        and node in t["hosts"]
        and t["directory"] == str(path.parent)
    )
    require(t["home"] == str(Path.home()) and t["repo"] == run.repo and t["profile"] != "default")
    require(all(k in t["pins"] for k in t["cli"]) and len(t["pins"]) == 7)
    verify_cli(t)
    return t, node, action


def verify_cli(t):
    for file, pin in t["pins"].items():
        f = Path(file)
        st = f.lstat()
        require(f.resolve(strict=True) == f and stat.S_ISREG(st.st_mode) and not st.st_mode & 0o022)
        require(st.st_uid in (0, os.getuid()) and sha256(f.read_bytes()).hexdigest() == pin)
        for d in f.parents:
            parent = d.lstat()
            require(stat.S_ISDIR(parent.st_mode) and parent.st_uid in (0, os.getuid()))
            # A root-owned sticky temp directory protects the next (owned) component.
            require(not parent.st_mode & 0o022 or (parent.st_uid == 0 and parent.st_mode & stat.S_ISVTX))


def private_json(path, obj):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(json.dumps(obj, sort_keys=True).encode())
        out.flush()
        os.fsync(fd)


def parse(data):
    return json.loads(data, object_pairs_hook=unique)


def call(args, env, data=b"", timeout=25):
    require(resource.getrlimit(resource.RLIMIT_CORE)[0] == 0)
    p = subprocess.run(
        args,
        cwd="/",
        env=env,
        input=data,
        capture_output=True,
        shell=False,
        close_fds=True,
        timeout=timeout,
    )
    require(p.returncode == 0 and not p.stderr and 0 < len(p.stdout) <= 1048576)
    return p.stdout


def timestamp(value):
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(instant.tzinfo is not None)
    return instant.timestamp()


def expires(row):
    return timestamp(row["expires_at"])


def nonempty(s):
    require(isinstance(s, str) and s.isprintable() and s and not s.isspace())
    return s


def uid(value):
    require(str(UUID(value)) == value and UUID(value).int)
    return value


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


class Session:
    def __init__(self, t, node):
        self.t, self.node = t, node
        self.name = "enroll6-" + node + "-only"
        self.profile = "enroll6-" + node + "-posture"
        self.env = dict(HOME=t["home"], PATH="/usr/bin:/bin:/usr/sbin:/sbin")
        self.base = Path(t["directory"]) / "issuer-run"
        self.claim = self.base / (node + ".claim")
        self.record = self.base / (node + ".issued")
        self.closed = self.base / (node + ".closed")
        self.attempt = self.base / (node + ".activating")
        self.rcpt = None

    def cf(self, *cmd):
        env = dict(
            self.env,
            CLOUDFLARE_TELEMETRY_DISABLED="1",
            CLOUDFLARE_AUTH_USE_KEYRING="true",
        )
        if cmd[0] != "auth":
            env["CLOUDFLARE_ACCOUNT_ID"] = self.t["account"]
        verify_cli(self.t)
        doc = parse(self.invoke(cmd, env))
        if isinstance(doc, dict) and "result" in doc:
            require(doc.get("success") is True and doc.get("errors") == [])
            return doc["result"]
        return doc

    def invoke(self, cmd, env):
        return call(self.t["cli"] + list(cmd), env)

    def identity(self):
        profile = self.t["profile"]
        entries = [r for r in self.cf("auth", "list") if r["name"] == profile]
        require(len(entries) == 1 and entries[0]["boundDirectories"] == [])
        who = self.cf("auth", "whoami", "--profile", profile, "--json")
        p = who["profile"]
        require(p["name"] == profile and p["source"] == "--profile" and p["overridden"] is False)
        require(who["authenticated"] is True and who["tokenValid"] is True)
        require(
            who["email"].casefold() == self.t["operator"]
            and [x["id"] for x in who["accounts"]] == [self.t["account"]]
        )
        require(isinstance(who["scopes"], list) and len(set(who["scopes"])) == len(who["scopes"]))
        require(set(who["scopes"]) - {"offline_access"} == SCOPES)

    def tokens(self, *args):
        return self.cf(
            "zero-trust",
            "access",
            "service-tokens",
            *args,
            "--profile",
            self.t["profile"],
        )

    def same_credential(self, row):
        require(row["name"] == self.name and uid(row["id"]) == self.rcpt["id"])
        require(timestamp(row["created_at"]) == self.rcpt["created"])
        require(sha256(nonempty(row["client_id"]).encode()).hexdigest() == self.rcpt["client_hash"])

    def bound(self, row):
        self.same_credential(row)
        require(row["duration"] in ("15m", "15m0s", "0h15m0s", "900s"))
        require(type(row["client_secret_version"]) is int and row["client_secret_version"] == 1)

    def check(self, enabled):
        row = self.tokens("get", self.rcpt["id"])
        self.bound(row)
        require(row["enabled"] is enabled and expires(row) <= self.rcpt["deadline"])
        if enabled:
            require(expires(row) > time.time() + 30)
        return row

    def issue(self):
        # Only list emits result_info on stderr. Require a clean exit and an exact empty JSON list.
        require(self.tokens("list", "--name", self.name, "--quiet") == [])
        started = time.time()
        private_json(self.claim, dict(node=self.node, start=started))
        row = self.tokens("create", "--name", self.name, "--duration", "15m", "--enabled=false")
        # No recovery by name, and no second POST after any ambiguous failure.
        require(row["name"] == self.name)
        self.rcpt = dict(
            id=uid(row["id"]),
            client_hash=sha256(nonempty(row["client_id"]).encode()).hexdigest(),
            created=timestamp(row["created_at"]),
            deadline=expires(row),
        )
        # Save the attributable receipt before acceptance checks so cleanup can reconcile it.
        private_json(self.record, self.rcpt)
        self.bound(row)
        require(started - 5 <= self.rcpt["created"] <= min(started + 30, time.time() + 5))
        require(started + 90 < expires(row) <= self.rcpt["created"] + 900)
        require(row["enabled"] is False)
        live = self.check(False)
        require(expires(live) == expires(row) and live["client_id"] == row["client_id"])
        return row["client_id"], nonempty(row["client_secret"])

    def disable(self):
        # Reconcile only this new UUID. No renew, rotate, delete or policy edit.
        saved = parse(read_file(self.record))
        claim = parse(read_file(self.claim))
        require(claim["node"] == self.node and claim["start"] - 5 <= saved["created"] <= claim["start"] + 30)
        require(saved["created"] < saved["deadline"] <= saved["created"] + 900)
        require(self.rcpt is None or saved == self.rcpt)
        self.rcpt = saved
        row = self.tokens("get", uid(saved["id"]))
        # Disable the identical object even if mutable fields no longer pass acceptance.
        self.same_credential(row)
        if os.path.lexists(self.attempt) or row.get("enabled") is not False:
            self.tokens("update", saved["id"], "--name", self.name, "--enabled=false")
        closed = self.tokens("get", saved["id"])
        self.same_credential(closed)
        require(closed["enabled"] is False and expires(closed) <= saved["deadline"])
        self.bound(closed)
        # A prior anomaly still vetoes acceptance even if the update normalized it.
        self.bound(row)
        require(type(row["enabled"]) is bool and expires(row) <= saved["deadline"])

    def receiver(self):
        return RECEIVE

    def channel(self):
        alias, user, arch, host, ip = self.t["hosts"][self.node]
        args = ["/usr/bin/ssh", "-T", "-a", "-x"]
        for opt in (
            "BatchMode=yes",
            "StrictHostKeyChecking=yes",
            "UpdateHostKeys=no",
            "ControlMaster=no",
            "ControlPath=none",
            "ClearAllForwardings=yes",
            "ConnectTimeout=8",
            "ConnectionAttempts=1",
            "PermitLocalCommand=no",
            "LogLevel=ERROR",
        ):
            args += ["-o", opt]
        cfg = call(args + ["-G", alias], self.env, timeout=6)
        settings = dict(x.split(" ", 1) for x in cfg.decode().splitlines() if " " in x)
        require(settings["user"] == user and settings["hostname"] == ip and settings["port"] == "22")
        require(
            all(
                settings.get(k, "none") == "none"
                for k in ("proxyjump", "proxycommand", "remotecommand", "hostkeyalias")
            )
        )
        remote = shlex.join(
            [
                "/usr/bin/sudo",
                "-n",
                "/usr/bin/python3",
                "-I",
                "-B",
                "-c",
                self.receiver(),
                host,
                user,
                arch,
                ip,
                self.profile,
                self.t["organization"],
            ]
        )
        return args + [alias, remote]

    def send(self, channel, client, secret):
        org = self.t["organization"]
        obj = {
            "organization_configs": {org: {"hardware_backed_registration": True}},
            "configs": [
                dict(
                    organization=org,
                    display_name=self.profile,
                    service_mode="postureonly",
                    auth_client_id=client,
                    auth_client_secret=secret,
                )
            ],
        }
        xml = plistlib.dumps(obj, sort_keys=False)
        data = xml[xml.index(b"<dict>") : xml.rindex(b"</dict>") + 7] + b"\n"
        require(len(data) <= 65536 and plistlib.loads(b'<plist version="1.0">' + data + b"</plist>") == obj)
        require(expires(self.check(False)) > time.time() + 90)
        require(self.channel() == channel)
        self.deliver(channel, data)

    def deliver(self, channel, data):
        require(call(channel, self.env, data, 30) == b"MDM_PRIVATE_OK\n")

    def match_observation(self, step, actual, expected):
        same(actual, expected)

    def observe(self, step, expected, seconds):
        """Wait for fresh, owner-only *nonsecret* observations from the supervising lane.
        Service-token scopes cannot read/update the enrollment app or the device list.
        """
        challenge = uuid4().hex
        request = dict(
            step=step,
            node=self.node,
            challenge=challenge,
            account=self.t["account"],
            service_token_id=self.rcpt["id"] if self.rcpt else None,
        )
        private_json(self.base / (self.node + "." + challenge + ".request"), request)
        # No token ID, client ID, raw exception or input in the console.
        print("WAIT", self.node, step, flush=True)
        evidence = self.base / (self.node + "." + challenge + ".observed")
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if os.path.lexists(evidence):
                raw = read_file(evidence)
                doc = parse(raw)
                require(doc.keys() == request.keys() | {"observed_at", "facts"})
                require(all(doc[k] == v for k, v in request.items()))
                require(
                    type(doc["observed_at"]) in (int, float) and 0 <= time.time() - doc["observed_at"] < 60
                )
                self.match_observation(step, doc["facts"], expected)
                return evidence, request, raw
            time.sleep(1)
        raise TimeoutError()

    def facts(self):
        return dict(
            profile=self.profile,
            mode="postureonly",
            os="linux",
            mode_switch=False,
            token_ids=[self.rcpt["id"]],
        )

    def prerequisites(self):
        arch = self.t["hosts"][self.node][2]
        return dict(
            package_sha256=self.t["sha256"][arch],
            tpm2=True,
            input_logged=False,
            old_healthy=True,
            no_reload_pending=True,
            new_mdm=True,
            policy_ids=[],
            company_scope_confirmed=True,
        )

    def enroll(self):
        require(not list(self.base.glob("recovery-*")))
        for n in self.t["hosts"]:
            if os.path.lexists(self.base / (n + ".claim")):
                require(n != self.node)
                same(
                    parse(read_file(self.base / (n + ".closed"))),
                    dict(accepted=True, disabled=True, detached=True),
                )
        require(not any(os.path.lexists(x) for x in (self.record, self.closed, self.attempt)))
        channel = self.channel()
        self.observe("before", self.prerequisites(), 180)
        self.provision(channel)

    def provision(self, channel):
        client, secret = self.issue()
        self.observe("profile", dict(self.facts(), policy_ids=[]), 300)
        self.send(channel, client, secret)
        del client, secret
        self.observe(
            "arm",
            dict(
                self.facts(),
                action="Service Auth",
                include=[self.rcpt["id"]],
                other_policy_ids=[],
                mdm_private=True,
            ),
            150,
        )
        require(expires(self.check(False)) > time.time() + 90)
        private_json(self.attempt, dict(id=self.rcpt["id"]))
        self.tokens("update", self.rcpt["id"], "--name", self.name, "--enabled=true")
        self.check(True)
        self.observe(
            "registration",
            dict(
                self.facts(),
                registration_delta=1,
                unexpected=0,
                match=True,
                hardware_bound=True,
                old_healthy=True,
            ),
            min(180, self.rcpt["deadline"] - time.time() - 30),
        )

    def pending_disable(self):
        return os.path.lexists(self.record) and not os.path.lexists(self.closed)

    def lifecycle(self, action):
        if action == "enroll":
            require(not any(os.path.lexists(x) for x in (self.claim, self.record, self.closed)))
        else:
            require(
                os.path.lexists(self.claim)
                and os.path.lexists(self.record)
                and not os.path.lexists(self.closed)
            )
        accepted = False
        try:
            if action == "enroll":
                self.enroll()
                accepted = True

        finally:
            if (action == "close" or self.rcpt is not None) and self.pending_disable():
                # No supervisor input is required to disable the credential. In particular,
                # a missing or negative receipt must never skip the disabled-state read.
                try:
                    self.disable()
                finally:
                    # Detachment is the independent safeguard even if the token API is down.
                    self.observe("detached", dict(policy_ids=[], unexpected=0), 90)
                if accepted:
                    self.observe(
                        "after",
                        dict(
                            self.facts(),
                            registration_delta=1,
                            match=True,
                            hardware_bound=True,
                            old_healthy=True,
                            policy_ids=[],
                            unexpected=0,
                        ),
                        90,
                    )
                private_json(self.closed, dict(accepted=accepted, disabled=True, detached=True))
            elif action == "close":
                raise ValueError("no attributable credential")


def same(actual, expected):
    # Python equality would also accept an integer in place of a JSON boolean.
    require(
        json.dumps(actual, sort_keys=True, allow_nan=False)
        == json.dumps(expected, sort_keys=True, allow_nan=False)
    )


def verify_first(first, approval):
    """Closed before an activation attempt. The cause of the missing answer is unknown."""
    node = first.node
    paths = sorted(first.base.glob(node + ".*"))
    require(len(paths) == 10 and not os.path.lexists(first.attempt))
    raw = {p.name: read_file(p) for p in paths}
    digest = sha256()
    for name, data in raw.items():
        digest.update(name.encode() + b"\0" + sha256(data).digest())
    require(digest.hexdigest() == approval["first_sha256"])
    claim = parse(raw.pop(first.claim.name))
    receipt = parse(raw.pop(first.record.name))
    same(
        parse(raw.pop(first.closed.name)),
        dict(accepted=False, disabled=True, detached=True),
    )
    require(set(claim) == {"node", "start"} and set(receipt) == {"id", "created", "deadline", "client_hash"})
    require(all(type(x) in (int, float) for x in (claim["start"], receipt["created"], receipt["deadline"])))
    require(claim["node"] == node and uid(receipt["id"]) == approval["prior_id"])
    require(claim["start"] - 5 <= receipt["created"] <= claim["start"] + 30)
    require(claim["start"] + 90 < receipt["deadline"])
    require(receipt["created"] < receipt["deadline"] <= receipt["created"] + 900)
    require(receipt["deadline"] <= time.time() and re.fullmatch("[0-9a-f]{64}", receipt["client_hash"]))
    first.rcpt = receipt
    observed = {}
    expected = {
        "before": first.prerequisites(),
        "profile": dict(first.facts(), policy_ids=[]),
        "arm": None,
        "detached": dict(policy_ids=[], unexpected=0),
    }
    for name in [n for n in raw if n.endswith(".request")]:
        request = parse(raw.pop(name))
        step, nonce = request["step"], request["challenge"]
        require(re.fullmatch("[0-9a-f]{32}", nonce) and name == f"{node}.{nonce}.request")
        same(
            request,
            dict(
                node=node,
                step=step,
                challenge=nonce,
                account=first.t["account"],
                service_token_id=None if step == "before" else receipt["id"],
            ),
        )
        facts = expected.pop(step)
        if facts is not None:
            seen = parse(raw.pop(f"{node}.{nonce}.observed"))
            require(type(seen["observed_at"]) in (int, float))
            observed[step] = seen["observed_at"]
            same(seen, dict(request, facts=facts, observed_at=seen["observed_at"]))
    require(not raw and not expected)
    # A missing arm response cannot establish elapsed time or a timeout.
    require(observed["before"] <= observed["profile"] <= observed["detached"])
    require(observed["detached"] <= approval["valid_from"])
    require(observed["before"] <= claim["start"] <= observed["profile"] < receipt["deadline"])
    require(observed["profile"] < observed["detached"])


def digest_text(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value))
    return value


def decision(first):
    """Only a reviewed incident adjudication. Never infer non-use or a timeout."""
    raw = read_file(first.base / ("approval-" + first.node + ".json"))
    require(sha256(raw).hexdigest() == RECOVERY_APPROVAL)
    grant = parse(raw)
    require(
        set(grant)
        == {
            "decision",
            "owner_reference",
            "review_reference",
            "history",
            "cause",
            "node",
            "target_sha256",
            "first_sha256",
            "prior_id",
            "metadata",
            "valid_from",
            "valid_until",
            "order",
        }
    )
    require(grant["decision"] == "preserve-unknown-mdm-after-verified-nonuse-once")
    require(grant["cause"] == "unanswered-arm-unresolved")
    require(nonempty(grant["owner_reference"]) != nonempty(grant["review_reference"]))
    require(grant["node"] == first.node and grant["target_sha256"] == TARGET)
    order = grant["order"]
    require(
        type(order) is list
        and order[0] == first.node
        and len(order) == len(first.t["hosts"])
        and set(order) == set(first.t["hosts"])
    )
    digest_text(grant["metadata"])
    require(type(grant["valid_from"]) is type(grant["valid_until"]) is int)
    require(grant["valid_from"] < grant["valid_until"])
    verify_first(first, grant)
    # An independent reviewer must inspect the actual evidence before pinning.
    # The visible absence of events in a filtered view is insufficient.
    history = grant["history"]
    report = read_file(first.base / ("history-" + first.node + ".json"))
    require(sha256(report).hexdigest() == digest_text(history["evidence_sha256"]))
    source = parse(report)
    same(
        source,
        dict(
            account=first.t["account"],
            node=first.node,
            first_sha256=grant["first_sha256"],
            source_sha256=digest_text(source["source_sha256"]),
            interval={k: v for k, v in history.items() if k != "evidence_sha256"},
        ),
    )
    same(
        history,
        dict(
            evidence_sha256=digest_text(history["evidence_sha256"]),
            id=first.rcpt["id"],
            start=first.rcpt["created"],
            end=grant["valid_from"],
            coverage="full-token-lifecycle",
            activations=0,
            uses=0,
            renewals=0,
        ),
    )
    require(first.rcpt["deadline"] <= grant["valid_from"])
    return grant


def fingerprint(obj):
    return sha256(json.dumps(obj, sort_keys=True, allow_nan=False).encode()).hexdigest()


def established(job):
    """Check the disabled credential by exact identity. An omitted field is not proof."""
    old = job.check(False)
    require(expires(old) == job.rcpt["deadline"] and old["last_seen_at"] is None)


def custody(job):
    return dict(
        approval_sha256=job.binding["approval_sha256"],
        first_sha256=job.binding["first_sha256"],
        metadata=job.grant["metadata"],
        disposition="isolated-never-restore",
    )


class Witnessed(Session):
    """Bind the live supervisor's independent OS and console observations to this attempt."""

    def __init__(self, t, node):
        super().__init__(t, node)
        self.witness = {}
        self.device = None

    def pending_disable(self):
        return True

    def check(self, enabled):
        row = super().check(enabled)
        if not enabled:
            require(row["last_seen_at"] is None)
        return row

    def intact(self):
        for path, raw in self.witness.items():
            require(read_file(path) == raw)

    def observe(self, step, expected, seconds):
        if step in ("registration", "after"):
            expected = dict(
                expected,
                host_sha256=fingerprint(self.t["hosts"][self.node]),
                host_device_sha256=None,
                cloud_device_sha256=None,
            )
        path, request, raw = super().observe(step, expected, seconds)
        self.witness[path] = raw
        self.witness[path.with_suffix(".request")] = json.dumps(request, sort_keys=True).encode()
        if step in ("registration", "after"):
            self.device = expected["host_device_sha256"]
        return path, request, raw

    def match_observation(self, step, actual, expected):
        if step in ("registration", "after"):
            device = digest_text(actual["host_device_sha256"])
            require(device == actual["cloud_device_sha256"])
            if step == "after":
                require(device == self.device)
            expected.update(host_device_sha256=device, cloud_device_sha256=device)
        super().match_observation(step, actual, expected)


class RecoveryRecord(Witnessed):
    """Attribute a single follow-up without relying on the continued availability of its admission files."""

    def __init__(self, first, binding):
        super().__init__(first.t, first.node)
        self.binding = dict(
            approval_sha256=digest_text(RECOVERY_APPROVAL),
            target_sha256=TARGET,
            node=self.node,
            first_sha256=digest_text(binding["first_sha256"]),
            prior_id_sha256=digest_text(binding["prior_id_sha256"]),
            prior_client_hash=digest_text(binding["prior_client_hash"]),
        )
        same(binding, self.binding)
        self.rule = "recovery-reserved-" + binding["first_sha256"]
        self.base = first.base / ("recovery-" + self.node)
        self.claim, self.record, self.closed, self.attempt = (
            self.base / path.name for path in (self.claim, self.record, self.closed, self.attempt)
        )
        self.name = f"enroll6-{self.node}-r1-only"
        self.profile = f"enroll6-{self.node}-r1-posture"

    def bind_issue(self):
        # Retain the exact pair used for audit, including across an auth refresh.
        self.snapshot = {p: read_file(p) for p in (self.claim, self.record)}
        h = sha256(fingerprint(self.binding).encode())
        for data in self.snapshot.values():
            h.update(sha256(data).digest())
        self.issued_marker = "recovery-issued-" + h.hexdigest()
        saved = parse(self.snapshot[self.record])
        if self.rcpt is None:
            self.rcpt = saved
        same(saved, self.rcpt)
        require(fingerprint(uid(saved["id"])) != self.binding["prior_id_sha256"])
        require(digest_text(saved["client_hash"]) != self.binding["prior_client_hash"])

    def unchanged(self):
        for path, data in self.snapshot.items():
            require(read_file(path) == data)

    def disable(self):
        if hasattr(self, "snapshot"):
            self.unchanged()
        super().disable()


class CloseOnly(RecoveryRecord):
    """Never consult admission history, create, enable or seal a success."""

    def verify_origin(self, home):
        private_dir(self.base)
        require(not os.path.lexists(self.closed))
        self.unchanged()
        require(read_file(self.base / "reserved") == self.reserved)
        audit_count(home, self.rule, 1)
        audit_count(home, self.issued_marker, 1)
        for action in ("recover", "recover-close"):
            audit_count(home, final_rule(self, action), 0)

    def tokens(self, *args):
        ident = self.rcpt["id"]
        require(args in (("get", ident), ("update", ident, "--name", self.name, "--enabled=false")))
        self.verify_origin(self.home)
        return super().tokens(*args)

    def reconcile(self, home):
        self.home = home
        self.reserved = json.dumps(self.binding, sort_keys=True).encode()
        self.bind_issue()
        issue_receipt(self)
        self.verify_origin(home)
        self.identity()
        self.lifecycle("close")


class Recovery(RecoveryRecord):
    """Inherit issuance, live observations and mandatory shutdown. Never reopen the original."""

    def __init__(self, first, grant, run):
        super().__init__(
            first,
            dict(
                approval_sha256=RECOVERY_APPROVAL,
                target_sha256=TARGET,
                node=first.node,
                first_sha256=grant["first_sha256"],
                prior_id_sha256=fingerprint(grant["prior_id"]),
                prior_client_hash=first.rcpt["client_hash"],
            ),
        )
        self.run = run
        self.first, self.grant = first, grant
        self.new_hash = None

    def receiver(self):
        return RECOVERY_RECEIVE

    def issue(self):
        pair = super().issue()
        self.bind_issue()
        require(self.snapshot[self.claim] == self.claim_bytes)
        require(self.run.ledger("allow", self.issued_marker) is True)
        audit_count(Path.home() / ".claude", self.issued_marker, 1)
        return pair

    def eligible(self):
        require(self.grant["valid_from"] <= time.time() < self.grant["valid_until"])
        for peer in self.t["hosts"]:
            if peer != self.node:
                require(not list(self.first.base.glob(peer + ".*")))
                require(not os.path.lexists(self.first.base / ("recovery-" + peer)))

    def guard(self):
        self.eligible()
        same(decision(self.first), self.grant)
        same(parse(read_file(self.base / "reserved")), self.binding)
        if self.rcpt is not None:
            self.unchanged()
            require(self.rcpt["id"] != self.grant["prior_id"])
            require(self.rcpt["client_hash"] != self.first.rcpt["client_hash"])
            require(self.rcpt["deadline"] <= self.grant["valid_until"])
        require(not os.path.lexists(self.closed))
        audit_count(Path.home() / ".claude", "recovery-reserved-" + self.grant["first_sha256"], 1)
        established(self.first)
        self.intact()
        if hasattr(self, "custody_marker"):
            same(parse(read_file(self.base / "custody")), custody(self))
            audit_count(Path.home() / ".claude", self.custody_marker, 1)
        require(self.grant["valid_from"] <= time.time() < self.grant["valid_until"])

    def tokens(self, *args):
        # Even a malformed create response or an interrupted close must not touch the prior UUID.
        if args[0] in ("get", "update"):
            require(uid(args[1]) != self.grant["prior_id"])
        if args[0] == "create":
            require(hasattr(self, "custody_marker"))
            self.claim_bytes = read_file(self.claim)
            self.guard()
            require(time.time() + 900 <= self.grant["valid_until"])
            require(0 <= time.time() - parse(self.claim_bytes)["start"] < 25)
        if args[0] == "update" and "--enabled=true" in args:
            self.guard()
            require(expires(self.check(False)) > time.time() + 90)
        return super().tokens(*args)

    def invoke(self, cmd, env):
        if cmd[:4] == ("zero-trust", "access", "service-tokens", "update"):
            require(uid(cmd[4]) == self.rcpt["id"])
            if hasattr(self, "snapshot"):
                self.unchanged()
            if "--enabled=true" in cmd:
                same(decision(self.first), self.grant)
                same(parse(read_file(self.attempt)), dict(id=self.rcpt["id"]))
                same(parse(read_file(self.base / "reserved")), self.binding)
                require(not os.path.lexists(self.closed))
                self.eligible()
                self.intact()
                evidence, request, raw = self.arm
                require(
                    read_file(evidence.with_suffix(".request"))
                    == json.dumps(request, sort_keys=True).encode()
                )
                require(read_file(evidence) == raw)
                now = time.time()
                require(0 <= now - parse(raw)["observed_at"] < 60 and self.rcpt["deadline"] > now + 90)
        return super().invoke(cmd, env)

    def envelope(self, operation, body=b""):
        meta = dict(
            operation=operation,
            metadata=self.grant["metadata"],
            prior=self.first.rcpt["client_hash"],
            client_hash=self.rcpt["client_hash"] if self.rcpt else None,
            new_hash=self.new_hash,
        )
        return json.dumps(meta).encode() + b"\n" + body

    def enroll(self):
        self.guard()
        channel = self.channel()
        require(channel == self.preflight)
        before = self.prerequisites()
        del before["new_mdm"]
        _, _, response = self.observe(
            "recovery-before",
            dict(
                before,
                operator_ready=True,
                prior_unused_confirmed=True,
                incident=custody(self),
                uninstalled=True,
                exclusive_custody=True,
                unexpected=0,
                registration_delta=0,
            ),
            180,
        )
        self.guard()
        require(self.channel() == channel)
        self.intact()
        require(time.time() + 900 <= self.grant["valid_until"])
        require(0 <= time.time() - parse(response)["observed_at"] < 60)
        require(call(channel, self.env, self.envelope("isolate")) == b"MDM_PRIVATE_OK\n")
        private_json(self.base / "custody", custody(self))
        self.custody_marker = "recovery-isolated-" + fingerprint(custody(self))
        require(self.run.ledger("allow", self.custody_marker) is True)
        audit_count(Path.home() / ".claude", self.custody_marker, 1)
        self.provision(channel)

    def deliver(self, channel, data):
        self.guard()
        require(self.rcpt["deadline"] > time.time() + 90)
        self.new_hash = sha256(data).hexdigest()
        super().deliver(channel, self.envelope("install", data))

    def observe(self, step, expected, seconds):
        if step == "profile":
            expected = dict(expected, unlinked_policy_ready=True)
        if step == "arm":
            expected = dict(expected, prior_unused_confirmed=True, issued_unused_confirmed=True)
        observed = super().observe(step, expected, seconds)
        if step == "arm":
            self.arm = observed
            self.guard()
            require(call(self.channel(), self.env, self.envelope("verify")) == b"MDM_PRIVATE_OK\n")
        elif step == "after":
            self.guard()
        return observed


def audit_count(home, rule, expected):
    # A lost reservation directory must not allow a second attempt.
    path = home / "hooks/ledger/guard-ledger.jsonl"
    s = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(s.st_mode) and s.st_nlink == 1)
    require(s.st_uid == os.getuid() and not s.st_mode & 0o022)
    key = "recipe-" + RECIPE + "-" + rule
    needle = key.encode()
    with path.open("rb") as log:
        require(os.path.samestat(s, os.fstat(log.fileno())))
        count = 0
        for line in log:
            if needle in line:
                row = parse(line)
                require(row["rule"] == key and row["component"] == "secret-register")
                require(row["decision"] == "allow" and row["source"] == "real")
                count += 1
        require(count == expected)


def private_dir(path):
    require(path.resolve(strict=True) == path)
    s = path.stat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == 0o700)


def verify_installed(run):
    home = Path.home() / ".claude"
    require(Path(__file__).resolve() == home / "scripts/lib/linux_enrollment.py")
    require(Path(run.ledger_lib).resolve() == home / "hooks/lib/aidd-ledger.sh")
    require(Path(inspect.getfile(run.ledger)).resolve() == home / "scripts/lib/secret_recipes.py")
    require(not os.environ.get("AIDD_LEDGER_PATH") and os.environ.get("AIDD_LEDGER_SOURCE", "real") == "real")
    return home


def issue_receipt(job):
    claim = parse(read_file(job.claim))
    r = parse(read_file(job.record))
    same(claim, dict(node=job.node, start=claim["start"]))
    same(
        r,
        dict(
            id=uid(r["id"]),
            created=r["created"],
            deadline=r["deadline"],
            client_hash=digest_text(r["client_hash"]),
        ),
    )
    require(all(type(x) in (int, float) for x in (claim["start"], r["created"], r["deadline"])))
    require(claim["start"] - 5 <= r["created"] <= claim["start"] + 30)
    require(claim["start"] + 90 < r["deadline"] <= r["created"] + 900)
    if job.rcpt is not None:
        same(r, job.rcpt)
    job.rcpt = r
    return claim["start"]


def successful(job, previous):
    """Rebuild a success from the exact locked files; no standalone success flag."""
    incident = isinstance(job, Recovery)
    parts = list(job.base.iterdir()) if incident else list(job.base.glob(job.node + ".*"))
    files = {p: read_file(p) for p in parts}
    start = issue_receipt(job)
    require(files[job.claim] == read_file(job.claim) and files[job.record] == read_file(job.record))
    if incident:
        job.unchanged()
        require(job.grant["valid_from"] <= start and job.rcpt["deadline"] <= job.grant["valid_until"])
        require(job.rcpt["client_hash"] != job.first.rcpt["client_hash"])
        same(parse(files[job.base / "reserved"]), job.binding)
        same(parse(files[job.base / "custody"]), custody(job))
    same(parse(files[job.closed]), dict(accepted=True, disabled=True, detached=True))
    same(parse(files[job.attempt]), dict(id=job.rcpt["id"]))
    # The only accepted transcript comprises six distinct challenge/answer pairs.
    require(len(files) == (18 if incident else 16))
    phases = {}
    for p, body in files.items():
        if p.suffix != ".request":
            continue
        req = parse(body)
        step, challenge = req["step"], req["challenge"]
        require(re.fullmatch("[0-9a-f]{32}", challenge) and p.name == f"{job.node}.{challenge}.request")
        require(step not in phases)
        same(
            req,
            dict(
                step=step,
                challenge=challenge,
                node=job.node,
                account=job.t["account"],
                service_token_id=None if step in ("recovery-before", "before") else job.rcpt["id"],
            ),
        )
        ans = parse(files[p.with_suffix(".observed")])
        same(ans, dict(req, observed_at=ans["observed_at"], facts=ans["facts"]))
        require(type(ans["observed_at"]) in (int, float))
        phases[step] = ans
    before = job.prerequisites()
    if incident:
        del before["new_mdm"]
        before.update(
            operator_ready=True,
            prior_unused_confirmed=True,
            incident=custody(job),
            uninstalled=True,
            exclusive_custody=True,
            unexpected=0,
            registration_delta=0,
        )
    else:
        before.update(previous_sha256=previous, predecessors_healthy=True)
    facts = job.facts()
    device = digest_text(phases["registration"]["facts"]["host_device_sha256"])
    match = dict(
        facts,
        registration_delta=1,
        unexpected=0,
        match=True,
        hardware_bound=True,
        old_healthy=True,
        host_sha256=fingerprint(job.t["hosts"][job.node]),
        host_device_sha256=device,
        cloud_device_sha256=device,
    )
    expected = {
        "recovery-before" if incident else "before": before,
        "profile": dict(facts, policy_ids=[]),
        "arm": dict(
            facts,
            action="Service Auth",
            include=[job.rcpt["id"]],
            other_policy_ids=[],
            mdm_private=True,
        ),
        "registration": match,
        "detached": dict(policy_ids=[], unexpected=0),
        "after": dict(match, policy_ids=[]),
    }
    if incident:
        expected["profile"].update(unlinked_policy_ready=True)
        expected["arm"]["prior_unused_confirmed"] = True
    expected["arm"]["issued_unused_confirmed"] = True
    require(phases.keys() == expected.keys())
    last = 0
    for step, f in expected.items():
        same(phases[step]["facts"], f)
        when = phases[step]["observed_at"]
        require(last <= when <= time.time())
        if step in ("before", "recovery-before"):
            require(when <= start)
        if step == "registration":
            require(start <= when < job.rcpt["deadline"])
        last = when
    for p, data in job.witness.items():
        require(files[p] == data)
    proof = fingerprint(
        dict(
            previous=previous,
            target=TARGET,
            node=job.node,
            files={p.name: sha256(data).hexdigest() for p, data in files.items()},
        )
    )
    return proof, device


def seal(run, job, previous):
    home = verify_installed(run)
    proof, _ = successful(job, previous)
    marker = "enrollment-proof-" + proof
    audit_count(home, marker, 0)
    require(run.ledger("allow", marker) is True)
    audit_count(home, marker, 1)
    require(successful(job, previous)[0] == proof)


def final_rule(job, action):
    return "disabled-recovery-" + job.node + "-" + action + "-" + job.issued_marker.split("-")[-1]


def reservation(node):
    return "peer-reserved-" + fingerprint([TARGET, RECOVERY_APPROVAL, node])


def advance(run, current):
    """No initial receipt is replaced. Join the single incident, its recovery and every earlier peer."""
    home = verify_installed(run)
    root = current.base
    digest_text(RECOVERY_ACCEPTANCE)
    dirs = list(root.glob("recovery-*"))
    require(len(dirs) == 1)
    node = dirs[0].name[len("recovery-") :]
    require(node in current.t["hosts"] and node != current.node)
    first = Session(current.t, node)
    grant = decision(first)
    order = grant["order"]
    index = order.index(current.node)
    require(not any(list(root.glob(n + ".*")) for n in order[index:] if n != current.node))
    previous = RECOVERY_APPROVAL
    ids = {grant["prior_id"]}
    clients = {first.rcpt["client_hash"]}
    devices = set()
    for n in order[:index]:
        if n == node:
            prior = Recovery(first, grant, run)
            private_dir(prior.base)
            prior.bind_issue()
            for marker in (
                "recovery-reserved-" + grant["first_sha256"],
                "recovery-isolated-" + fingerprint(custody(prior)),
                prior.issued_marker,
                final_rule(prior, "recover"),
            ):
                audit_count(home, marker, 1)
            audit_count(home, final_rule(prior, "recover-close"), 0)
        else:
            audit_count(home, reservation(n), 1)
            prior = Witnessed(current.t, n)
        proof, device = successful(prior, previous)
        if n == node:
            require(proof == RECOVERY_ACCEPTANCE)
        audit_count(home, "enrollment-proof-" + proof, 1)
        require(
            device not in devices and prior.rcpt["id"] not in ids and prior.rcpt["client_hash"] not in clients
        )
        ids.add(prior.rcpt["id"])
        clients.add(prior.rcpt["client_hash"])
        devices.add(device)
        Session.check(prior, False)
        previous = proof
    established(first)
    same(decision(first), grant)
    return previous, devices, ids, clients


class Following(Witnessed):
    def __init__(self, t, node, run):
        super().__init__(t, node)
        self.run = run

    def enroll(self):
        require(not list(self.base.glob(self.node + ".*")))
        self.chain = advance(self.run, self)
        home = verify_installed(self.run)
        marker = reservation(self.node)
        audit_count(home, marker, 0)
        require(self.run.ledger("allow", marker) is True)
        audit_count(home, marker, 1)
        channel = self.channel()
        self.observe(
            "before",
            dict(
                self.prerequisites(),
                previous_sha256=self.chain[0],
                predecessors_healthy=True,
            ),
            180,
        )
        self.provision(channel)

    def tokens(self, *args):
        if args[0] in ("get", "update"):
            require(args[1] not in self.chain[2])
        if args[0] == "create" or "--enabled=true" in args:
            if args[0] == "create":
                self.witness[self.claim] = read_file(self.claim)
            audit_count(verify_installed(self.run), reservation(self.node), 1)
            require(advance(self.run, self) == self.chain)
            self.intact()
            if args[0] == "create":
                require(0 <= time.time() - parse(self.witness[self.claim])["start"] < 25)
                require(0 <= time.time() - parse(self.witness[self.before])["observed_at"] < 60)
            if "--enabled=true" in args:
                require(self.rcpt["client_hash"] not in self.chain[3])
                require(expires(self.check(False)) > time.time() + 90)
                require(0 <= time.time() - parse(self.witness[self.arm])["observed_at"] < 60)
                same(parse(read_file(self.attempt)), dict(id=self.rcpt["id"]))
                require(not os.path.lexists(self.closed))
                self.intact()
        return super().tokens(*args)

    def issue(self):
        pair = super().issue()
        require(self.rcpt["client_hash"] not in self.chain[3])
        self.witness[self.record] = json.dumps(self.rcpt, sort_keys=True).encode()
        self.intact()
        return pair

    def observe(self, step, expected, seconds):
        if step == "arm":
            expected = dict(expected, issued_unused_confirmed=True)
        result = super().observe(step, expected, seconds)
        if step == "before":
            self.before = result[0]
        elif step == "arm":
            self.arm = result[0]
        elif step in ("registration", "after"):
            require(self.device not in self.chain[1])
        return result


def recover(run, first, action):
    home = verify_installed(run)
    if action == "recover-close":
        folder = first.base / ("recovery-" + first.node)
        private_dir(folder)
        job = CloseOnly(first, parse(read_file(folder / "reserved")))
        job.reconcile(home)
    else:
        require(action == "recover" and RECOVERY_ACCEPTANCE is None)
        grant = decision(first)
        job = Recovery(first, grant, run)
        job.eligible()
        require(time.time() + 900 <= grant["valid_until"] and not os.path.lexists(job.base))
        audit_count(home, job.rule, 0)
        # Authentication and the pinned route must work before spending the reservation.
        job.identity()
        job.preflight = job.channel()
        established(first)
        require(call(job.preflight, job.env, job.envelope("inspect")) == b"MDM_PRIVATE_OK\n")
        same(decision(first), grant)
        job.eligible()
        audit_count(home, job.rule, 0)
        require(time.time() + 900 <= grant["valid_until"])
        job.base.mkdir(mode=0o700)
        private_dir(job.base)
        private_json(job.base / "reserved", job.binding)
        require(run.ledger("allow", job.rule) is True)
        audit_count(home, job.rule, 1)
        job.identity()
        job.lifecycle("enroll")
    same(
        parse(read_file(job.closed)),
        dict(accepted=action == "recover", disabled=True, detached=True),
    )
    job.unchanged()
    final = final_rule(job, action)
    require(run.ledger("allow", final) is True)
    audit_count(home, final, 1)
    if action == "recover":
        same(decision(first), grant)
        for marker in (job.rule, job.custody_marker, job.issued_marker):
            audit_count(home, marker, 1)
        seal(run, job, RECOVERY_APPROVAL)
    print("CLOSED", job.node, action, "recovery disabled and detached")


def execute(run, argv):
    t, node, action = target(run, argv)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    recovery = action in ("recover", "recover-close")
    if recovery:
        require(not run.dry and RECOVERY_APPROVAL is not None)
    if run.dry:
        run.ledger("allow", "offline")
        print(
            "OFFLINE",
            node,
            action,
            "target and CLI pins match; no login, network or credential",
        )
        return
    job = Session(t, node)
    require(os.getuid() != 0 and run.ledger_lib and os.path.isfile(run.ledger_lib))
    require(job.base.resolve(strict=True) == job.base and job.base.is_dir())
    info = job.base.stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)
    with open(Path(run.repo_dir) / "enrollment6-review-target.json", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if recovery:
            return recover(run, job, action)
        if action == "enroll" and RECOVERY_ACCEPTANCE is not None:
            digest_text(RECOVERY_APPROVAL)
        if action == "enroll" and RECOVERY_APPROVAL is not None:
            job = Following(t, node, run)
        job.identity()
        job.lifecycle(action)
        if isinstance(job, Following):
            require(advance(run, job) == job.chain)
            seal(run, job, job.chain[0])
    run.ledger("allow", "disabled-" + node)
    print(
        "CLOSED",
        node,
        action,
        "credential disabled; supervisor observed policy detached",
    )
