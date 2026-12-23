"""Shared session, local receipt checks and isolated receiver loading."""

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

import runpy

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


def sibling(name):
    # The dispatcher runs under -I. Never search the current directory or PYTHONPATH.
    path = Path(__file__).resolve().with_name(name)
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid in (0, os.getuid()) and not st.st_mode & 0o022)
    return runpy.run_path(str(path))


_receiver = sibling("linux_enrollment_receiver.py")
RECEIVE = _receiver["RECEIVE"]
RECOVERY_RECEIVE = _receiver["RECOVERY_RECEIVE"]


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
    verify_initial_observations(first, approval, raw, claim["start"])


def verify_initial_observations(first, approval, raw, start):
    node, receipt = first.node, first.rcpt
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
    require(observed["before"] <= start <= observed["profile"] < receipt["deadline"])
    require(observed["profile"] < observed["detached"])


def digest_text(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value))
    return value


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


def successful(job, previous, incident, target):
    """Rebuild a success from the exact locked files; no standalone success flag."""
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
    phases = read_phases(job, files, incident)
    device = digest_text(phases["registration"]["facts"]["host_device_sha256"])
    expected = expected_phases(job, previous, device, incident)
    check_phases(job, phases, expected, start)
    for p, data in job.witness.items():
        require(files[p] == data)
    proof = fingerprint(
        dict(
            previous=previous,
            target=target,
            node=job.node,
            files={p.name: sha256(data).hexdigest() for p, data in files.items()},
        )
    )
    return proof, device


def read_phases(job, files, incident):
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
    return phases


def expected_phases(job, previous, device, incident):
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
    return expected


def check_phases(job, phases, expected, start):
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
