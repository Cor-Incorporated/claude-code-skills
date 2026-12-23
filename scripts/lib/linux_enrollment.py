"""One disabled service token for one pinned Linux client. Only called from the recipe dispatcher."""

import fcntl
import json
import os
import plistlib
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
TARGET = "45f848fd881f11e49e0530e21c423b8b926199b814a04a0d899c8c31990d9c2a"
SCOPES = {"user:read", "account:read", "access-service-token.read", "access-service-token.write"}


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
    require(action in ("enroll", "close"))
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
        t["version"] == 2 and len(t["hosts"]) == 5 and node in t["hosts"] and t["directory"] == str(path.parent)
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
        args, cwd="/", env=env, input=data, capture_output=True, shell=False, close_fds=True, timeout=timeout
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


RECEIVE = r"""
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
        env = dict(self.env, CLOUDFLARE_TELEMETRY_DISABLED="1", CLOUDFLARE_AUTH_USE_KEYRING="true")
        if cmd[0] != "auth":
            env["CLOUDFLARE_ACCOUNT_ID"] = self.t["account"]
        verify_cli(self.t)
        doc = parse(call(self.t["cli"] + list(cmd), env))
        if isinstance(doc, dict) and "result" in doc:
            require(doc.get("success") is True and doc.get("errors") == [])
            return doc["result"]
        return doc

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
        return self.cf("zero-trust", "access", "service-tokens", *args, "--profile", self.t["profile"])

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
                RECEIVE,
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
        require(call(channel, self.env, data, 30) == b"MDM_PRIVATE_OK\n")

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
                doc = parse(read_file(evidence))
                require(doc.keys() == request.keys() | {"observed_at", "facts"})
                require(all(doc[k] == v for k, v in request.items()))
                require(0 <= time.time() - doc["observed_at"] < 60)
                require(json.dumps(doc["facts"], sort_keys=True) == json.dumps(expected, sort_keys=True))
                return
            time.sleep(1)
        raise TimeoutError()

    def facts(self):
        return dict(
            profile=self.profile, mode="postureonly", os="linux", mode_switch=False, token_ids=[self.rcpt["id"]]
        )

    def enroll(self):
        for n in self.t["hosts"]:
            if os.path.lexists(self.base / (n + ".claim")):
                require(n != self.node and parse(read_file(self.base / (n + ".closed")))["accepted"] is True)
        require(not any(os.path.lexists(x) for x in (self.record, self.closed, self.attempt)))
        channel = self.channel()
        arch = self.t["hosts"][self.node][2]
        self.observe(
            "before",
            dict(
                package_sha256=self.t["sha256"][arch],
                tpm2=True,
                input_logged=False,
                old_healthy=True,
                no_reload_pending=True,
                new_mdm=True,
                policy_ids=[],
                company_scope_confirmed=True,
            ),
            180,
        )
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
            if (
                (action == "close" or self.rcpt is not None)
                and os.path.lexists(self.record)
                and not os.path.lexists(self.closed)
            ):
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


def execute(run, argv):
    t, node, action = target(run, argv)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if run.dry:
        run.ledger("allow", "offline")
        print("OFFLINE", node, action, "target and CLI pins match; no login, network or credential")
        return
    job = Session(t, node)
    require(os.getuid() != 0 and run.ledger_lib and os.path.isfile(run.ledger_lib))
    require(job.base.resolve(strict=True) == job.base and job.base.is_dir())
    info = job.base.stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)
    with open(Path(run.repo_dir) / "enrollment6-review-target.json", "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        job.identity()
        job.lifecycle(action)
    run.ledger("allow", "disabled-" + node)
    print("CLOSED", node, action, "credential disabled; supervisor observed policy detached")
