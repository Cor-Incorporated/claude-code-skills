"""Incident branch of the reviewed Linux recipe. Never a standalone enrollment entry."""

import os
import re
import runpy
import stat
import subprocess
import tempfile
import time
from hashlib import sha256
from pathlib import Path

api = globals()["dispatcher"]
source = Path(__file__).resolve().with_name("linux_incident_evidence.py")
st = source.lstat()
if not stat.S_ISREG(st.st_mode) or st.st_uid not in (0, os.getuid()) or st.st_mode & 0o022:
    raise ValueError("unsafe evidence source")
e = runpy.run_path(str(source), init_globals={"dispatcher": api})
require, same, read, parse = (api[k] for k in ("require", "same", "read_file", "parse"))
fp, pin = api["fingerprint"], api["INCIDENT_DECISION"]
Witnessed, Session = api["Witnessed"], api["Session"]


def verify_signature(root, grant, signature, domain, payload):
    # Use a private copy of the exact checked public bytes. Never ask for a signing key.
    key = read(root / "examiner.pub")
    require(sha256(key).hexdigest() == grant["examiner_key_sha256"])
    require(re.fullmatch(rb"ssh-ed25519 [A-Za-z0-9+/]{68}\n", key))
    sig = read(signature)
    principal = grant["roles"]["examiner"]
    with tempfile.TemporaryDirectory() as d:
        auth = Path(d) / "allowed"
        auth.write_bytes(principal.encode() + b" " + key)
        path = Path(d) / "proof"
        path.write_bytes(sig)
        proc = subprocess.run(
            [
                "/usr/bin/ssh-keygen",
                "-Y",
                "verify",
                "-f",
                str(auth),
                "-I",
                principal,
                "-n",
                "linux-incident-" + domain,
                "-s",
                str(path),
            ],
            input=payload,
            env={"PATH": "/usr/bin:/bin"},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        require(proc.returncode == 0)
    require(read(signature) == sig and read(root / "examiner.pub") == key)


def audit(home, run, marker):
    api["audit_count"](home, marker, 0)
    require(run.ledger("allow", marker) is True)
    api["audit_count"](home, marker, 1)


def reservation(g, index):
    if index == 0:
        return "recovery-reserved-" + g["first_sha256"]
    return "peer-reserved-" + fp([api["TARGET"], pin, g["order"][index]])


def existing(ctx):
    for prior in ctx["prior"]:
        Session.check(prior, False)
    api["established"](ctx["first"])


class Admission:
    def __init__(self, run, job, lock):
        self.run, self.job, self.lock = run, job, lock
        self.home = api["verify_installed"](run)
        self.root = Path(run.repo_dir) / "incident-review"
        api["private_dir"](self.root)
        self.count = len([n for n in job.t["hosts"] if os.path.lexists(job.base / ("incident-" + n))])
        self.folder = self.root / str(self.count)
        self.snapshot = None

    def check(self, pending=False, active=False):
        target = Path(self.lock.name)
        require(os.path.samestat(target.lstat(), os.fstat(self.lock.fileno())))
        same(e["pinned"](target, api["TARGET"]), self.job.t)
        api["verify_cli"](self.job.t)
        api["private_dir"](self.root)
        api["private_dir"](self.folder)
        raw = read(self.folder / "snapshot.json")
        first, g = e["decision"](self.job.t, self.folder)
        verify_signature(self.root, g, self.root / (str(self.count) + ".sig"), "review", raw)
        require(self.snapshot is None or raw == self.snapshot)
        ctx = {}
        count = e["verify_chain"](
            self.job.t, self.folder, pending=pending, active=self.job.node if active else None, context=ctx
        )
        require(count == self.count and self.job.node == g["order"][min(count, 4)])
        require(read(self.folder / "snapshot.json") == raw and ctx["snapshot"] == sha256(raw).hexdigest())
        expected = g["order"][: count + int(active)]
        require(set(first.base.glob("incident-*")) == {first.base / ("incident-" + n) for n in expected})
        # Every predecessor must come from the same reviewed branch, even if a later
        # examiner presents a new projection for an earlier point in time.
        previous = pin
        ids, clients = [g["prior_id"]], [first.rcpt["client_hash"]]
        for i, prior in enumerate(ctx["prior"]):
            row_pin = parse(raw)["evidence"][i]
            row = e["pinned"](self.folder / f"stage-{i}.json", row_pin)
            original_folder = self.root / str(i)
            api["private_dir"](original_folder)
            original = read(original_folder / "snapshot.json")
            verify_signature(self.root, g, self.root / (str(i) + ".sig"), "review", original)
            original_hash = sha256(original).hexdigest()
            api["audit_count"](self.home, "incident-reviewed-" + fp([pin, original_hash]), 1)
            prior_snapshot = parse(original)
            require(prior_snapshot["evidence"][:i] == parse(raw)["evidence"][:i])
            obs = e["pinned"](original_folder / f"stage-{i}.json", prior_snapshot["evidence"][i])
            same(obs, dict(observation=row["observation"]))
            prior.directory = first.base / ("incident-" + prior.node)
            api["private_dir"](prior.directory)
            prior.ticket = dict(
                first=i == 0,
                reservation=reservation(g, i),
                excluded=sorted(ids),
                clients=sorted(clients),
                snapshot=original_hash,
                parent=fp([previous, fp(row["observation"])]),
            )
            same(parse(read(prior.directory / "ticket")), prior.ticket)
            old_open = read(prior.directory / "open.json")
            verify_signature(self.root, g, prior.directory / "open.sig", "open", old_open)
            same(
                parse(old_open),
                dict(
                    node=prior.node,
                    tpm=g["tpm"][prior.node],
                    host=fp(self.job.t["hosts"][prior.node]),
                    receipt=prior.rcpt,
                    profile=prior.profile,
                    observation=row["preopen"],
                ),
            )
            for side in ("cloud", "host"):
                e["original"](prior.directory, row["preopen"][side]["origin"])
            for marker in (
                ticket_marker(prior),
                issue_marker(prior),
                "incident-open-" + fp([pin, prior.node, row["preopen"]]),
            ):
                api["audit_count"](self.home, marker, 1)
            terminal(self.home, prior, closed=1, reconciled=0)
            previous = fp([row["acceptance"]["proof"], row_pin])
            ids.append(prior.rcpt["id"])
            clients.append(prior.rcpt["client_hash"])
        require(read(self.folder / "snapshot.json") == raw)
        require(os.path.samestat(target.lstat(), os.fstat(self.lock.fileno())))
        same(e["pinned"](target, api["TARGET"]), self.job.t)
        api["verify_first"](first, g)
        require(g["valid_from"] <= time.time() < g["valid_until"])
        self.snapshot = raw
        return ctx

    def certify(self):
        ctx = self.check(pending=True)
        self.job.identity()
        existing(ctx)
        self.check(pending=True)
        audit(self.home, self.run, "incident-reviewed-" + fp([pin, ctx["snapshot"]]))
        self.check()


def relocate(job, first):
    if first:
        job.base = job.base / ("recovery-" + job.node)
        for attr in ("claim", "record", "closed", "attempt"):
            setattr(job, attr, job.base / getattr(job, attr).name)
        job.name = f"enroll6-{job.node}-r1-only"
        job.profile = f"enroll6-{job.node}-r1-posture"


def ticket_marker(job):
    return "incident-ticket-" + fp([pin, api["TARGET"], job.node, job.ticket])


def issue_marker(job):
    return "incident-issued-" + fp(
        [ticket_marker(job), *[sha256(read(p)).hexdigest() for p in (job.claim, job.record)]]
    )


def terminal(home, job, *, closed, reconciled):
    # File loss is never authority to repeat a terminal action.
    suffix = fp([pin, job.node, job.rcpt])
    api["audit_count"](home, "incident-closed-" + suffix, closed)
    api["audit_count"](home, "incident-reconciled-" + suffix, reconciled)


class Bound(Witnessed):
    def __init__(self, job, run):
        super().__init__(job.t, job.node)
        self.home = api["verify_installed"](run)
        self.run = run
        self.directory = self.base / ("incident-" + job.node)

    def reserved(self):
        api["private_dir"](self.directory)
        api["private_dir"](self.base)
        same(parse(read(self.directory / "ticket")), self.ticket)
        for marker in (self.ticket["reservation"], ticket_marker(self)):
            api["audit_count"](self.home, marker, 1)

    def origin(self):
        self.reserved()
        require(not os.path.lexists(self.closed))

    def attributable(self):
        self.origin()
        api["issue_receipt"](self)
        require(self.rcpt["id"] not in self.ticket["excluded"])
        require(self.rcpt["client_hash"] not in self.ticket["clients"])
        api["audit_count"](self.home, issue_marker(self), 1)
        terminal(self.home, self, closed=0, reconciled=0)

    def tokens(self, *args):
        if args[0] in ("get", "update"):
            require(self.rcpt and api["uid"](args[1]) == self.rcpt["id"])
            require(args[1] not in self.ticket["excluded"])
        return super().tokens(*args)

    def reconcile(self):
        # Closure needs the audited reservation and issue pair, not a valid admission window.
        api["private_dir"](self.directory)
        self.ticket = parse(read(self.directory / "ticket"))
        api["audit_count"](self.home, ticket_marker(self), 1)
        relocate(self, self.ticket["first"])
        self.attributable()
        self.identity()
        self.lifecycle("close")
        same(parse(read(self.closed)), dict(accepted=False, disabled=True, detached=True))
        terminal(self.home, self, closed=0, reconciled=0)
        audit(self.home, self.run, "incident-reconciled-" + fp([pin, self.node, self.rcpt]))
        terminal(self.home, self, closed=0, reconciled=1)

    def invoke(self, cmd, env):
        if cmd[0] != "auth":
            ident = self.rcpt["id"]
            require(cmd[:3] == ("zero-trust", "access", "service-tokens"))
            require(cmd[3:-2] in (("get", ident), ("update", ident, "--name", self.name, "--enabled=false")))
            self.attributable()
        return super().invoke(cmd, env)


class Attempt(Bound):
    def __init__(self, admission):
        super().__init__(admission.job, admission.run)
        self.adm = admission
        self.ctx = admission.check()
        require(admission.count < 5)
        self.grant = self.ctx["grant"]
        self.first = self.ctx["first"]
        self.initial = admission.count == 0
        self.parent = self.ctx["parent"]
        self.new_hash = None
        self.ticket = dict(
            first=self.initial,
            reservation=reservation(self.grant, admission.count),
            excluded=sorted(self.ctx["ids"]),
            clients=sorted(self.ctx["clients"]),
            snapshot=self.ctx["snapshot"],
            parent=self.parent,
        )
        relocate(self, self.initial)
        if self.initial:
            self.binding = dict(
                approval_sha256=pin,
                target_sha256=api["TARGET"],
                node=self.node,
                first_sha256=self.grant["first_sha256"],
                prior_id_sha256=fp(self.grant["prior_id"]),
                prior_client_hash=self.first.rcpt["client_hash"],
            )

    def reserve(self):
        self.identity()
        self.preflight = self.channel()
        existing(self.ctx)
        if self.initial:
            require(
                api["call"](self.preflight, self.env, api["Recovery"].envelope(self, "inspect"))
                == b"MDM_PRIVATE_OK\n"
            )
        self.adm.check()
        self.directory.mkdir(mode=0o700)
        api["private_dir"](self.directory)
        api["private_json"](self.directory / "ticket", self.ticket)
        if self.initial:
            self.base.mkdir(mode=0o700)
            api["private_dir"](self.base)
            api["private_json"](self.base / "reserved", self.binding)
        audit(self.home, self.run, self.ticket["reservation"])
        audit(self.home, self.run, ticket_marker(self))
        self.guard()

    def guard(self):
        ctx = self.adm.check(active=True)
        require(ctx["parent"] == self.parent)
        self.origin()
        self.intact()
        if self.initial:
            same(parse(read(self.base / "reserved")), self.binding)
            if hasattr(self, "custody_marker"):
                same(parse(read(self.base / "custody")), api["custody"](self))
                api["audit_count"](self.home, self.custody_marker, 1)
        if self.rcpt:
            self.attributable()
            require(self.rcpt["deadline"] + e["CLOSE_RESERVE"] <= self.grant["valid_until"])
        else:
            require(0 <= time.time() - ctx["when"] < 60)
            require(time.time() + e["ISSUE_WINDOW"] <= self.grant["valid_until"])

    def receiver(self):
        return api["RECOVERY_RECEIVE"] if self.initial else super().receiver()

    def enroll(self):
        self.guard()
        channel = self.channel()
        require(channel == self.preflight)
        before = self.prerequisites()
        if self.initial:
            del before["new_mdm"]
            before.update(
                operator_ready=True,
                incident=api["custody"](self),
                uninstalled=True,
                exclusive_custody=True,
                registration_delta=0,
                unexpected=0,
                prior_history="unknown",
                containment=self.parent,
            )
        else:
            before.update(previous_sha256=self.parent, predecessors_healthy=True)
        self.before = self.observe("recovery-before" if self.initial else "before", before, 60)[0]
        existing(self.ctx)
        self.guard()
        require(self.channel() == channel)
        self.check_before()
        if self.initial:
            require(
                api["call"](channel, self.env, api["Recovery"].envelope(self, "isolate"))
                == b"MDM_PRIVATE_OK\n"
            )
            proof = api["custody"](self)
            api["private_json"](self.base / "custody", proof)
            self.custody_marker = "recovery-isolated-" + fp(proof)
            audit(self.home, self.run, self.custody_marker)
        self.provision(channel)

    def check_before(self):
        self.intact()
        now = time.time()
        before = parse(read(self.before))["observed_at"]
        require(self.ctx["when"] <= before <= now < self.ctx["when"] + 60)

    def issue(self):
        pair = super().issue()
        require(self.rcpt["client_hash"] not in self.ctx["clients"])
        require(parse(read(self.before))["observed_at"] <= self.rcpt["created"])
        self.intact()
        api["issue_receipt"](self)
        if self.initial:
            api["RecoveryRecord"].bind_issue(self)
            audit(self.home, self.run, self.issued_marker)
        audit(self.home, self.run, issue_marker(self))
        self.guard()
        return pair

    def deliver(self, channel, data):
        self.guard()
        start = api["issue_receipt"](self)
        require(self.rcpt["deadline"] > time.time() + 90)
        require(max(start, self.rcpt["created"]) <= self.profile_at <= time.time())
        if self.initial:
            self.new_hash = sha256(data).hexdigest()
            data = api["Recovery"].envelope(self, "install", data)
        super().deliver(channel, data)

    def open_proof(self, *, closed=False):
        raw = read(self.directory / "open.json")
        verify_signature(self.adm.root, self.grant, self.directory / "open.sig", "open", raw)
        doc = parse(raw)
        row = doc["observation"]
        same(
            doc,
            dict(
                node=self.node,
                tpm=self.grant["tpm"][self.node],
                host=fp(self.t["hosts"][self.node]),
                receipt=self.rcpt,
                profile=self.profile,
                observation=row,
            ),
        )
        checked = e["containment"](
            row,
            self.first,
            self.grant,
            self.parent,
            self.ctx["ids"] | {self.rcpt["id"]},
            self.ctx["devices"],
            True,
        )
        start = api["issue_receipt"](self)
        require(max(start, self.rcpt["created"]) <= self.profile_at <= checked <= time.time())
        if closed:
            # Replay the signed instant at which the short-lived opening was used.
            same(parse(read(self.closed)), dict(accepted=True, disabled=True, detached=True))
            require(checked == self.open_at)
            require(checked <= parse(read(self.arm))["observed_at"] < self.profile_at + 60)
        else:
            require(time.time() < checked + 60)
            self.open_at = checked
        for side in ("cloud", "host"):
            ref = row[side]["origin"]
            require(ref not in self.ctx["origins"])
            e["original"](self.directory, ref)
        return "incident-open-" + fp([pin, self.node, row])

    def observe(self, step, expected, seconds):
        if step == "profile" and self.initial:
            expected = dict(expected, unlinked_policy_ready=True)
        if step == "arm":
            self.guard()
            print("WAIT", self.node, "independent-preopen", flush=True)
            end = time.monotonic() + 60
            while not os.path.lexists(self.directory / "open.sig") and time.monotonic() < end:
                time.sleep(1)
            self.open_marker = self.open_proof()
            audit(self.home, self.run, self.open_marker)
            expected = dict(expected, issued_unused_confirmed=True)
            if self.initial:
                expected.update(prior_history="unknown", containment=self.parent)
        result = super().observe(step, expected, seconds)
        if step == "arm":
            self.arm = result[0]
            if self.initial:
                require(
                    api["call"](self.channel(), self.env, api["Recovery"].envelope(self, "verify"))
                    == b"MDM_PRIVATE_OK\n"
                )
        if step == "profile":
            self.profile_at = parse(result[2])["observed_at"]
        if step in ("registration", "after"):
            require(self.device not in self.ctx["devices"])
        return result

    def invoke(self, cmd, env):
        if cmd[:4] == ("zero-trust", "access", "service-tokens", "create"):
            self.witness[self.claim] = read(self.claim)
            existing(self.ctx)
            self.guard()
            self.check_before()
            require(not self.initial or hasattr(self, "custody_marker"))
            require(0 <= time.time() - parse(self.witness[self.claim])["start"] < 25)
            require(time.time() + e["ISSUE_WINDOW"] <= self.grant["valid_until"])
        if "--enabled=true" in cmd:
            same(parse(read(self.attempt)), dict(id=self.rcpt["id"]))
            existing(self.ctx)
            require(api["expires"](self.check(False)) > time.time() + 90)
            self.guard()
            require(self.open_proof() == self.open_marker)
            api["audit_count"](self.home, self.open_marker, 1)
            now = time.time()
            require(self.open_at <= parse(read(self.arm))["observed_at"] <= now < self.profile_at + 60)
            same(parse(read(self.attempt)), dict(id=self.rcpt["id"]))
            self.intact()
            require(self.rcpt["deadline"] > now + 90)
            require(now + e["CLOSE_RESERVE"] <= self.grant["valid_until"])
        return Session.invoke(self, cmd, env)

    def finish(self):
        same(parse(read(self.closed)), dict(accepted=True, disabled=True, detached=True))
        self.intact()
        existing(self.ctx)
        Session.check(self, False)
        self.adm.check(active=True)
        self.reserved()
        api["issue_receipt"](self)
        api["audit_count"](self.home, issue_marker(self), 1)
        require(self.open_proof(closed=True) == self.open_marker)
        api["audit_count"](self.home, self.open_marker, 1)
        self.intact()
        terminal(self.home, self, closed=0, reconciled=0)
        if self.initial:
            audit(self.home, self.run, api["final_rule"](self, "recover"))
        audit(self.home, self.run, "incident-closed-" + fp([pin, self.node, self.rcpt]))
        args = (self.first, self.grant, self.node, self.parent, self.home)
        proof = e["replay"](*args, publishing=True)[0]
        terminal(self.home, self, closed=1, reconciled=0)
        audit(self.home, self.run, "enrollment-proof-" + proof)
        require(e["replay"](*args)[0] == proof)
        terminal(self.home, self, closed=1, reconciled=0)


def execute(run, job, action, lock):
    if action == "incident-close":
        Bound(job, run).reconcile()
        print("CLOSED ONLY", job.node)
        return
    admission = Admission(run, job, lock)
    if action == "incident-review":
        admission.certify()
        print("REVIEWED", job.node, admission.count, "history=unknown")
        return
    attempt = Attempt(admission)
    attempt.reserve()
    attempt.lifecycle("enroll")
    attempt.finish()
    print("CLOSED", job.node, "independent acceptance pending")
