"""One disabled service token for one pinned Linux client. Only called from the recipe dispatcher."""

import fcntl
import inspect
import json
import os
import resource
import runpy
import stat
import time
from hashlib import sha256
from pathlib import Path

RECIPE = "cloudflare-linux-enrollment"
# A separate, reviewed adoption must pin one owner decision here AND in the recipe.
RECOVERY_APPROVAL = None
RECOVERY_ACCEPTANCE = None
INCIDENT_DECISION = None
INCIDENT_ACTIONS = ("incident-review", "incident-enroll", "incident-close")
TARGET = "45f848fd881f11e49e0530e21c423b8b926199b814a04a0d899c8c31990d9c2a"

_session_file = Path(__file__).resolve().with_name("linux_enrollment_session.py")
_info = _session_file.lstat()
if not stat.S_ISREG(_info.st_mode) or _info.st_uid not in (0, os.getuid()) or _info.st_mode & 0o022:
    raise ValueError("unsafe session source")
_session = runpy.run_path(str(_session_file))
Session = _session["Session"]
SCOPES = _session["SCOPES"]
require = _session["require"]
unique = _session["unique"]
read_file = _session["read_file"]
verify_cli = _session["verify_cli"]
call = _session["call"]
private_json = _session["private_json"]
parse = _session["parse"]
same = _session["same"]
fingerprint = _session["fingerprint"]
verify_first = _session["verify_first"]
digest_text = _session["digest_text"]
nonempty = _session["nonempty"]
uid = _session["uid"]
expires = _session["expires"]
established = _session["established"]
custody = _session["custody"]
issue_receipt = _session["issue_receipt"]
RECOVERY_RECEIVE = _session["RECOVERY_RECEIVE"]


def contract(name, recipe):
    expected = dict(
        kind=RECIPE,
        names=["CF_LINUX_ENROLLMENT"],
        values=["enrollment_pair"],
        params=["node", "action"],
        destination="new-root-only-mdm",
        recovery_approval_sha256=RECOVERY_APPROVAL,
        recovery_acceptance_sha256=RECOVERY_ACCEPTANCE,
        incident_decision_sha256=INCIDENT_DECISION,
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
    if INCIDENT_DECISION is not None or action in INCIDENT_ACTIONS:
        digest_text(INCIDENT_DECISION)
        require(action in INCIDENT_ACTIONS and not run.dry)
        require(RECOVERY_APPROVAL is None and RECOVERY_ACCEPTANCE is None)
    else:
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
    check_history(first, grant)
    return grant


def check_history(first, grant):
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
    collected = history["collected_at"]
    require(type(collected) is int and grant["valid_from"] <= collected <= time.time())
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
            denials=0,
            failures=0,
            counts_reconciled=True,
            collected_at=collected,
        ),
    )
    require(first.rcpt["deadline"] <= grant["valid_from"])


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

    def verify_markers(self):
        # Check again after external waits and immediately before enable, never in disable.
        home = Path.home() / ".claude"
        require(read_file(self.base / "reserved") == json.dumps(self.binding, sort_keys=True).encode())
        audit_count(home, self.rule, 1)
        if hasattr(self, "custody_marker"):
            same(parse(read_file(self.base / "custody")), custody(self))
            audit_count(home, self.custody_marker, 1)
        if self.rcpt is not None:
            self.unchanged()
            audit_count(home, self.issued_marker, 1)

    def guard(self):
        self.eligible()
        same(decision(self.first), self.grant)
        self.verify_markers()
        if self.rcpt is not None:
            require(self.rcpt["id"] != self.grant["prior_id"])
            require(self.rcpt["client_hash"] != self.first.rcpt["client_hash"])
            require(self.rcpt["deadline"] <= self.grant["valid_until"])
        require(not os.path.lexists(self.closed))
        established(self.first)
        self.intact()
        self.eligible()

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
                self.verify_markers()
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


def successful(job, previous):
    return _session["successful"](job, previous, isinstance(job, Recovery), TARGET)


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
        if action in INCIDENT_ACTIONS:
            verify_installed(run)
            require(os.path.samestat(os.fstat(lock.fileno()), Path(lock.name).lstat()))
            same(target(run, argv)[0], t)
            module = Path(__file__).resolve().with_name("linux_incident_flow.py")
            st = module.lstat()
            require(stat.S_ISREG(st.st_mode) and st.st_uid in (0, os.getuid()) and not st.st_mode & 0o022)
            flow = runpy.run_path(str(module), init_globals={"dispatcher": globals()})
            return flow["execute"](run, job, action, lock)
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
