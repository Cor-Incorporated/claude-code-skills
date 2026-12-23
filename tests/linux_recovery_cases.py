"""Recovery regression. Only temporary plans, fake providers and synthetic MDM files."""

import contextlib
import fcntl
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

base = runpy.run_path(str(Path(__file__).with_name("linux_enrollment_cases.py")))
api = base["M"]
write = api["private_json"]
OLD = uuid4().hex
PRIOR_SECRET = uuid4().hex


def digest(data):
    return sha256(data).hexdigest()


def snapshot(folder):
    return digest(
        b"".join(
            p.name.encode() + b"\0" + sha256(p.read_bytes()).digest() for p in sorted(folder.glob("node1.*"))
        )
    )


class Trial(base["Fake"]):
    @property
    def label(self):
        return "enroll6-node1-r1" if self.node == "node1" else "enroll6-" + self.node

    def __init__(self, d, fail):
        super().__init__(d, "node1", fail)
        self.lib = d / ".claude/scripts/lib"
        self.lib.mkdir(parents=True)
        for name in ("secret_recipes.py", "slack_oauth_code.py"):
            shutil.copyfile(base["LIB"] / name, self.lib / name)
        self.ledger = d / ".claude/hooks/lib/aidd-ledger.sh"
        self.ledger.parent.mkdir(parents=True)
        shutil.copyfile(base["ROOT"] / "hooks/lib/aidd-ledger.sh", self.ledger)
        self.log = self.ledger.parents[1] / "ledger/guard-ledger.jsonl"
        if fail != "ledger-unavailable":
            self.log.parent.mkdir()
            self.log.touch(mode=0o600)
        self.out = self.base / "recovery-node1"
        self.approval = self.base / "approval-node1.json"
        self.clock = int(time.time())
        self.previous = str(uuid4())
        self.seen = []
        self.steps = []
        self.received = []
        self.parent = d / "mock-linux/cloudflare-warp"
        self.parent.mkdir(mode=0o700, parents=True)
        self.mdm = self.parent / "mdm.xml"
        self.saved = self.parent.with_name("cloudflare-warp-quarantine-1") / "mdm.xml"
        first = api["Session"](self.t, self.node)
        self.original = b"unparseable unknown material"
        self.read_attempts = 0
        self.earlier = {}
        self.mdm.write_bytes(self.original)
        self.mdm.chmod(0o600)
        self.created = self.clock - 1200
        self.offset = 0
        first.rcpt = dict(
            id=self.previous,
            client_hash=digest(OLD.encode()),
            created=self.created,
            deadline=self.created + 900,
        )
        st = self.mdm.lstat()
        self.opaque = st.st_ino
        metadata = digest(
            repr(
                (
                    st.st_dev,
                    self.parent.stat().st_ino,
                    st.st_ino,
                    st.st_size,
                    st.st_mtime_ns,
                    st.st_ctime_ns,
                )
            ).encode()
        )
        write(first.claim, dict(node=self.node, start=self.created))
        write(first.record, first.rcpt)
        if fail != "unclosed":
            write(
                first.closed,
                dict(
                    accepted=fail == "already-accepted",
                    disabled=fail != "not-disabled",
                    detached=fail != "attached",
                ),
            )
        if fail == "activated":
            write(first.attempt, dict(id=self.previous))
        for step, facts in (
            ("before", first.prerequisites()),
            ("profile", dict(first.facts(), policy_ids=[])),
            ("arm", None),
            ("detached", dict(policy_ids=[], unexpected=0)),
        ):
            nonce = uuid4().hex
            req = dict(
                node=self.node,
                step=step,
                challenge=nonce,
                account=self.t["account"],
                service_token_id=None if step == "before" else self.previous,
            )
            f = self.base / ("node1." + nonce + ".request")
            write(f, req)
            if step == "arm" and fail == "late-arm":
                write(
                    f.with_suffix(".observed"),
                    dict(req, observed_at=self.created, facts={}),
                )
            if facts is not None:
                if fail == "foreign-profile" and step == "profile":
                    facts["token_ids"] = [str(uuid4())]
                when = self.created + {"before": -2, "profile": 30, "detached": 215}[step]
                if fail == "interrupted" and step == "detached":
                    when = self.created + 10
                write(f.with_suffix(".observed"), dict(req, observed_at=when, facts=facts))
        self.grant = dict(
            decision="preserve-unknown-mdm-after-verified-nonuse-once",
            owner_reference="synthetic-owner",
            review_reference="" if fail == "no-review" else "synthetic-review",
            cause="timeout" if fail == "claimed-timeout" else "unanswered-arm-unresolved",
            history=dict(
                id=self.previous,
                start=self.created,
                end=self.clock - 60,
                evidence_sha256=digest(b"synthetic coverage"),
                coverage="filtered" if fail == "partial" else "full-token-lifecycle",
                activations=1 if fail == "activation-history" else 0,
                uses=None if fail == "unknown-use" else 0,
                renewals=1 if fail == "renewal-history" else 0,
            ),
            order=list(self.t["hosts"]),
            node="node2" if fail == "other-node" else self.node,
            prior_id=self.previous,
            first_sha256=snapshot(self.base),
            target_sha256=self.pin,
            metadata=metadata,
            valid_from=self.clock - 60,
            valid_until=self.clock + 1200 if fail != "expired" else self.clock - 1,
        )
        if fail == "old-decision":
            self.grant["decision"] = "preserve-unknown-and-enroll-once"
        if fail == "bad-order":
            self.grant["order"].pop()
        history = self.grant["history"]
        ref = self.base / "history-node1.json"
        source = dict(
            account=self.t["account"],
            node="node1",
            first_sha256=self.grant["first_sha256"],
            source_sha256=digest(b"synthetic independent evidence"),
            interval={k: v for k, v in history.items() if k != "evidence_sha256"},
        )
        if fail == "wrong-report":
            source["node"] = "node2"
        write(ref, source)
        history["evidence_sha256"] = digest(ref.read_bytes())
        if fail == "changed-report":
            ref.write_bytes(ref.read_bytes() + b" ")
        if fail == "missing-report":
            ref.unlink()
        write(self.approval, self.grant)
        pin = self.decision_pin = digest(self.approval.read_bytes())
        if fail == "missing":
            self.approval.unlink()
        if fail == "self-edited":
            self.approval.write_bytes(self.approval.read_bytes() + b" ")
        if fail == "tamper":
            first.claim.write_bytes(first.claim.read_bytes() + b" ")
        if fail == "metadata-drift":
            self.mdm.write_bytes(self.original + b" ")
        if fail == "same-size":
            self.mdm.write_bytes(b"x" * len(self.original))
            os.utime(self.mdm, ns=(st.st_atime_ns, st.st_mtime_ns - 2_000_000_000))
        if fail == "old-mode":
            self.mdm.chmod(0o640)
        if fail == "link":
            original = self.parent.parent / "symlink-target"
            self.mdm.rename(original)
            self.mdm.symlink_to(original)
        if fail == "prior-recovery":
            self.saved.parent.mkdir()
        if fail == "hardlink":
            os.link(self.mdm, self.parent.parent / "same-inode")
        if fail == "foreign-file":
            (self.parent / "other").touch()
        if fail == "peer-open":
            write(self.base / "node2.claim", {})
        if fail == "peer-recovery":
            (self.base / "recovery-node2").mkdir()
        if fail == "peer-failed":
            write(self.base / "node2.claim", {})
            write(self.base / "node2.closed", dict(accepted=False))
        if fail == "ledger-unavailable":
            (d / ".claude/hooks/ledger").touch()
        source = base["CODE"].read_text().replace(api["TARGET"], self.pin)
        if fail not in ("not-adopted", "book-only"):
            source = source.replace("RECOVERY_APPROVAL = None", "RECOVERY_APPROVAL = " + repr(pin))
        self.module = self.lib / "linux_enrollment.py"
        self.module.write_text(source)
        book = json.loads((base["LIB"] / base["DECL"]).read_bytes())
        spec = book["recipes"][base["NAME"]]
        spec["target_sha256"] = self.pin
        if fail not in ("not-adopted", "code-only"):
            spec["recovery_approval_sha256"] = pin
        write(self.lib / base["DECL"], book)

    def attest(self, path, obj):
        step = obj["step"]
        n = obj["node"]
        if self.fail == "reactivated-" + step:
            next(iter(self.earlier.values()))["enabled"] = True
        if self.fail == "read-lost-" + step:
            next(iter(self.earlier.values())).pop("enabled")
        common = dict(
            profile=self.label + "-posture",
            mode="postureonly",
            os="linux",
            mode_switch=False,
            token_ids=[self.uuid],
        )
        if step == "before":
            facts = dict(
                package_sha256=self.t["sha256"][self.t["hosts"][n][2]],
                tpm2=True,
                input_logged=False,
                old_healthy=True,
                no_reload_pending=True,
                new_mdm=True,
                policy_ids=[],
                company_scope_confirmed=True,
                predecessors_healthy=True,
                previous_sha256=self.latest(),
            )
            if self.fail == "unhealthy":
                facts["predecessors_healthy"] = False
        elif step == "profile":
            facts = dict(common, policy_ids=[])
        elif step == "arm":
            facts = dict(
                common,
                action="Service Auth",
                include=[self.uuid],
                other_policy_ids=[],
                mdm_private=True,
            )
        else:
            handle = digest(n.encode())
            if self.fail == "duplicate-device":
                handle = digest(b"node1")
            if self.fail == "device-change" and step == "after":
                handle = digest(b"different")
            facts = dict(
                common,
                registration_delta=1,
                unexpected=0,
                match=True,
                hardware_bound=True,
                old_healthy=True,
                host_sha256=api["fingerprint"](self.t["hosts"][n]),
                host_device_sha256=handle,
                cloud_device_sha256=handle,
            )
            if step == "after":
                facts["policy_ids"] = []
            if self.fail == step:
                facts["unexpected"] = 1
            if self.fail == "device-mismatch":
                facts["cloud_device_sha256"] = digest(b"other")
            if self.fail == "no-device":
                del facts["host_device_sha256"]
            if self.fail == "host-mismatch":
                facts["host_sha256"] = digest(b"wrong-host")
            if self.fail == "typed":
                facts["hardware_bound"] = 1
        if step == "arm":
            facts["issued_unused_confirmed"] = True
        write(path, obj)
        write(
            path.with_suffix(".observed"),
            dict(obj, observed_at=time.time(), facts=facts),
        )

    def latest(self):
        return [
            json.loads(s)["rule"].split("enrollment-proof-")[1]
            for s in self.log.read_text().splitlines()
            if "enrollment-proof-" in s
        ][-1]

    def adopt(self, which="both"):
        proof = self.latest()
        if which != "book":
            self.module.write_text(
                self.module.read_text().replace(
                    "RECOVERY_ACCEPTANCE = None", "RECOVERY_ACCEPTANCE = " + repr(proof)
                )
            )
        if which != "code":
            book = self.lib / base["DECL"]
            b = json.loads(book.read_bytes())
            b["recipes"][base["NAME"]]["recovery_acceptance_sha256"] = proof
            book.write_text(json.dumps(b))

    def follow(self, n, fail=""):
        self.earlier[self.uuid] = self.service
        self.node = n
        self.ops = []
        self.fail = fail
        self.uuid = str(uuid4())
        self.service = None
        with patch.dict(base["Fake"].call.__globals__, CID=uuid4().hex):
            return self.dispatch("enroll", n)

    def write(self, path, obj):
        if path.suffix == ".request":
            self.steps.append(obj["step"])
        if path.suffix == ".request" and (
            obj["step"] in ("registration", "after") or (self.node != "node1" and obj["step"] != "detached")
        ):
            if obj["step"] == "registration" and self.fail == "forged-closed":
                write(
                    (
                        self.out / "node1.closed"
                        if self.node == "node1"
                        else self.base / (self.node + ".closed")
                    ),
                    dict(accepted=True, disabled=True, detached=True),
                )
            return self.attest(path, obj)
        if path.suffix == ".activating" and self.fail == "activation-drift":
            obj = dict(id=self.previous)
        if path.suffix != ".request" or obj["step"] not in (
            "recovery-before",
            "profile",
            "arm",
        ):
            with patch.object(time, "time", return_value=time.time() + self.offset):
                return super().write(path, obj)
        write(path, obj)
        if obj["step"] == "recovery-before":
            facts = dict(
                package_sha256="amd",
                tpm2=True,
                input_logged=False,
                old_healthy=True,
                no_reload_pending=True,
                policy_ids=[],
                company_scope_confirmed=True,
                incident=dict(
                    approval_sha256=self.decision_pin,
                    metadata=self.grant["metadata"],
                    first_sha256=self.grant["first_sha256"],
                    disposition="isolated-never-restore",
                ),
                uninstalled=self.fail != "installed",
                exclusive_custody=self.fail != "concurrent",
                unexpected=0,
                registration_delta=0,
                operator_ready=True,
                prior_unused_confirmed=True,
            )
            if self.fail == "unknown-prior":
                del facts["prior_unused_confirmed"]
            if self.fail == "not-ready":
                facts["operator_ready"] = False
            if self.fail == "prior-registration":
                facts["registration_delta"] = 1
        else:
            facts = dict(
                profile=self.label + "-posture",
                mode="postureonly",
                os="linux",
                mode_switch=False,
                token_ids=[self.uuid],
                policy_ids=[],
                unlinked_policy_ready=self.fail != "policy",
            )
            if obj["step"] == "arm":
                self.arm_file = path.with_suffix(".observed")
                del facts["policy_ids"], facts["unlinked_policy_ready"]
                facts.update(
                    action="Service Auth",
                    include=[self.uuid],
                    other_policy_ids=[],
                    mdm_private=True,
                    prior_unused_confirmed=True,
                    issued_unused_confirmed=True,
                )
                if self.fail == "arm":
                    facts["other_policy_ids"] = ["unexpected"]
                if self.fail == "unknown-arm-prior":
                    del facts["prior_unused_confirmed"]
                if self.fail == "unknown-new":
                    del facts["issued_unused_confirmed"]
        write(
            path.with_suffix(".observed"),
            dict(obj, observed_at=time.time(), facts=facts),
        )

    def call(self, args, env, data=b"", timeout=25):
        self.seen.append(args[0])
        if self.fail == "close-race" and "whoami" in args:
            p = self.out / "node1.issued"
            p.write_bytes(p.read_bytes() + b" ")
        for ident, row in self.earlier.items():
            if ident in args:
                assert args[5] == "get"
                return json.dumps(row).encode()
        if self.node == "node1" and args[0] == "/usr/bin/ssh" and "-G" not in args:
            return self.remote(args, data)
        if self.previous in args:
            assert args[2:6] == ["zero-trust", "access", "service-tokens", "get"] and args[6] == self.previous

            def stamp(value):
                return datetime.fromtimestamp(value, timezone.utc).isoformat()

            old = dict(
                name="enroll6-node1-only",
                id=self.previous,
                creation=0,
                created_at=stamp(self.created),
                expires_at=stamp(self.created + 900),
                client_id=OLD,
                client_secret_version=1,
                duration="15m",
                last_seen_at=stamp(self.created) if self.fail == "prior-use" else None,
                enabled=self.fail == "still-enabled",
            )
            if self.fail == "old-field-absent":
                del old["last_seen_at"]
            return json.dumps(old).encode()
        if self.fail == "used-new" and "get" in args and "deliver" in self.ops:
            self.service["last_seen_at"] = datetime.now(timezone.utc).isoformat()
        output = super().call(args, env, data, timeout)
        if args[0] != "/usr/bin/ssh" and args[2:6] == ["zero-trust", "access", "service-tokens", "get"]:
            row = json.loads(output)
            if self.fail != "omitted-last-seen":
                row.setdefault("last_seen_at", None)
            return json.dumps(row).encode()
        return output

    def run_receiver(self, ns, argv, data):
        # Remap every absolute path in the receiver. No host probes or process changes.
        root = self.parent.parent

        def path(name):
            if name == "/sys/class/tpm/tpm0/tpm_version_major":
                return SimpleNamespace(read_text=lambda: "1" if self.fail == "no-tpm" else "2")
            assert name in (
                "/var/lib/cloudflare-warp",
                "/var",
                "/var/lib",
                "/etc/systemd/system",
                "/usr/lib/systemd/system",
                "/run/systemd/system",
            )
            if name == "/var/lib/cloudflare-warp":
                return self.parent
            if name in ("/var", "/var/lib"):
                return root
            return root / name.lstrip("/")

        def exists(name):
            if name in ("/usr/bin/warp-cli", "/usr/bin/warp-svc"):
                return self.fail == "existing-cli"
            assert Path(name).is_relative_to(root)
            if str(name).endswith("/warp-svc.service"):
                return self.fail == "existing-unit"
            return os.path.lexists(name)

        def host(args, **kwargs):
            assert kwargs["check"] and kwargs["capture_output"] and kwargs["stdin"] == subprocess.DEVNULL
            if args[0] == "/usr/sbin/ip":
                assert args[1:] == ["-j", "-4", "addr", "show", "dev", "tailscale0"]
                ip = "192.0.2.99" if self.fail == "wrong-ip" else "192.0.2.1"
                result = json.dumps([dict(addr_info=[dict(local=ip)])]).encode()
            else:
                assert args == ["/usr/bin/dpkg-query", "-W", "-f=${Package}\n"]
                result = b"cloudflare-mesh\n" if self.fail == "existing-package" else b"bash\n"
            return subprocess.CompletedProcess(args, 0, result, b"")

        def handoff(*parts):
            self.received.append(parts[3]["operation"])
            real_handoff(*parts)

        real_handoff = ns["handoff"]
        fake_os = SimpleNamespace(**vars(os))
        fake_os.path = SimpleNamespace(lexists=exists, samestat=os.path.samestat)
        fake_os.environ = {"SUDO_USER": "other" if self.fail == "wrong-user" else "example"}
        fake_os.geteuid = lambda: 0
        fake_os.umask = lambda mode: None
        fake_os.uname = lambda: SimpleNamespace(nodename="node1", machine="x86_64")
        ns.update(
            os=fake_os,
            Path=path,
            handoff=handoff,
            resource=SimpleNamespace(RLIMIT_CORE=0, setrlimit=lambda *_: None),
            subprocess=SimpleNamespace(DEVNULL=subprocess.DEVNULL, run=host),
            sys=SimpleNamespace(
                argv=["-c", *argv], platform="linux", stdin=SimpleNamespace(buffer=io.BytesIO(data))
            ),
        )
        ns["main"]()

    def remote(self, args, data):
        import shlex

        cmd = shlex.split(args[-1])
        assert cmd[:6] == ["/usr/bin/sudo", "-n", "/usr/bin/python3", "-I", "-B", "-c"]
        assert cmd[7:] == [
            "node1",
            "example",
            "amd64",
            "192.0.2.1",
            self.label + "-posture",
            "example-team",
        ]
        assert all(x not in repr(args) for x in (OLD, PRIOR_SECRET, base["CID"], base["SECRET"]))
        code = cmd[6]
        compile(code, "receiver", "exec")
        # Exercise main with local-only host facts and the actual filesystem handoff.
        ns = {}
        exec(code.split("try:main()")[0], ns)
        header, body = data.split(b"\n", 1)
        meta = json.loads(header)
        op = meta["operation"]
        if op == "install":
            assert self.service["enabled"] is False
            self.ops.append("deliver")
        if op == "isolate" and self.fail == "drift":
            self.mdm.write_bytes(b"different-length")
        if op == "verify" and self.fail == "custody-drift":
            self.saved.chmod(0o640)
        if op == "verify" and self.fail == "after-swap":
            self.mdm.write_bytes(b"new config changed")

        original = Path.lstat

        def metadata(path):
            st = original(path)
            # A positional stat_result loses nanoseconds. Keep the real filesystem values.
            info = SimpleNamespace(**{k: getattr(st, k) for k in dir(st) if k.startswith("st_")})
            info.st_uid = info.st_gid = 0
            if path == self.mdm:
                if self.fail == "bad-owner":
                    info.st_uid = 9999
                elif self.fail == "mtime-only":
                    info.st_mtime_ns += 1
                elif self.fail == "ctime-only":
                    info.st_ctime_ns += 1
            return info

        def isolate(a, b):
            if self.fail == "isolate-error":
                raise OSError()
            assert a == self.parent and b == self.saved.parent
            if sys.platform == "linux":
                return native(a, b)
            # macOS fixture only, not used by deployed receiver.
            assert not b.exists()
            a.rename(b)

        native = ns["isolate"]
        ns["isolate"] = isolate
        real_open = os.open
        real_io = io.open

        def descriptor_only(fd, *args, **kwargs):
            assert isinstance(fd, int) and os.fstat(fd).st_ino != self.opaque
            return real_io(fd, *args, **kwargs)

        def no_read(path, *args, **kwargs):
            if os.path.lexists(path):
                if original(Path(path)).st_ino == self.opaque:
                    self.read_attempts += 1
                    raise AssertionError("opaque inode accessed")
            return real_open(path, *args, **kwargs)

        try:
            with (
                patch.object(Path, "lstat", metadata),
                patch.object(os, "open", no_read),
                patch.object(io, "open", descriptor_only),
                patch("builtins.open", descriptor_only),
            ):
                self.run_receiver(ns, cmd[7:], data)
        except (OSError, ValueError):
            raise ValueError("fixture receiver rejected") from None
        if op == "isolate" and self.fail == "isolate-lost":
            raise TimeoutError()
        if op == "install" and self.fail == "response-lost":
            raise TimeoutError()
        if op == "verify" and self.fail == "late-trace":
            write(self.base / "node1.activating", {})
        if op == "verify" and self.fail == "claim-drift":
            (self.out / "node1.claim").write_bytes(b"{}")
        if op == "verify" and self.fail == "late-edit":
            self.approval.write_bytes(self.approval.read_bytes() + b" ")
        if op == "verify" and self.fail == "expired-while-waiting":
            self.offset = 1201
        if op == "verify" and self.fail == "stale-arm":
            self.offset = 60
        if op == "verify" and self.fail in ("changed-answer", "changed-request"):
            p = self.arm_file if self.fail == "changed-answer" else self.arm_file.with_suffix(".request")
            p.write_bytes(p.read_bytes() + b" ")
        return b"MDM_PRIVATE_OK\n"

    def dispatch(self, action="recover", node="node1"):
        mod = runpy.run_path(str(self.module))["execute"].__globals__

        class Clock:
            monotonic = staticmethod(time.monotonic)
            sleep = staticmethod(time.sleep)

        Clock.time = lambda: time.time() + self.offset
        mod.update(call=self.call, private_json=self.write, time=Clock)
        dispatcher = runpy.run_path(str(self.lib / "secret_recipes.py"))["main"]
        out = io.StringIO()
        env = dict(
            HOME=str(self.d),
            PATH=os.environ["PATH"],
            AIDD_SECRET_LEDGER_LIB=str(self.ledger),
        )
        if self.fail == "redirect":
            env["AIDD_LEDGER_PATH"] = str(self.d / "elsewhere")

        def adapter(path):
            assert Path(path).name == "linux_enrollment.py"
            return mod

        real = subprocess.run

        def audit(cmd, **kwargs):
            assert cmd[0] == "bash" and "aidd_ledger_append_record" in cmd[2]
            rule = json.loads(cmd[5])["rule"]
            for phase, marker in (
                ("issued", "recovery-issued-"),
                ("final", "disabled-recovery-"),
                ("proof", "enrollment-proof-"),
                ("custody", "recovery-isolated-"),
            ):
                if marker in rule:
                    if self.fail == phase + "-missing":
                        return subprocess.CompletedProcess(cmd, 0)
                    if self.fail == phase + "-duplicate":
                        real(cmd, **kwargs)
            return real(cmd, **kwargs)

        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(runpy, "run_path", side_effect=adapter),
            patch.object(subprocess, "run", side_effect=audit),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            result = dispatcher(base["args"](self.d, node, action))
        for marker in (OLD, PRIOR_SECRET, base["CID"], base["SECRET"]):
            assert marker not in out.getvalue()
            for p in self.d.rglob("*"):
                if p.is_file() and "mock-linux" not in p.parts:
                    assert marker.encode() not in p.read_bytes()
        return result


DENY_LOCAL = (
    "not-adopted missing self-edited book-only code-only expired other-node unclosed activated "
    "not-disabled attached foreign-profile tamper ledger-unavailable redirect locked peer-open "
    "peer-failed peer-recovery already-accepted late-arm interrupted no-review claimed-timeout old-decision partial unknown-use activation-history renewal-history bad-order wrong-report changed-report missing-report"
).split()
HOST_DENY = "no-tpm wrong-ip wrong-user existing-cli existing-unit existing-package".split()
PREFLIGHT = (
    HOST_DENY
    + (
        "scope account peer still-enabled metadata-drift foreign-file hardlink bad-owner old-mode link "
        "prior-recovery prior-use old-field-absent same-size mtime-only ctime-only"
    ).split()
)
DENY_CREATE = (
    "duplicate not-ready prior-registration unknown-prior installed concurrent drift isolate-error isolate-lost custody-missing custody-duplicate"
).split()
DENY_ENABLE = (
    "ambiguous omitted-last-seen policy response-lost arm after-swap custody-drift late-trace "
    "claim-drift activation-drift late-edit expired-while-waiting used-new unknown-arm-prior unknown-new stale-arm "
    "changed-answer changed-request issued-missing issued-duplicate"
).split()
DENY_ACCEPT = "registration lost disable detached after forged-closed final-missing final-duplicate proof-missing proof-duplicate device-change device-mismatch host-mismatch no-device typed".split()


def test(fail):
    with tempfile.TemporaryDirectory() as raw:
        t = Trial(Path(raw).resolve(), fail)
        original = snapshot(t.base)
        old_inode = t.mdm.stat().st_ino
        with (t.d / "enrollment6-review-target.json").open("rb") as fd:
            if fail == "locked":
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = t.dispatch()
        assert t.read_attempts == 0, fail
        if t.saved.exists() and fail != "drift":
            assert t.saved.stat().st_ino == old_inode
            assert not t.mdm.exists() or t.mdm.stat().st_ino != old_inode
        assert result == int(bool(fail)), fail
        if fail != "late-trace":
            assert snapshot(t.base) == original
        if fail in PREFLIGHT:
            assert not t.ops and not t.out.exists() and not t.saved.exists(), fail
            assert "recovery-reserved" not in t.log.read_text() and not t.steps, fail
            if fail in HOST_DENY:
                assert not t.received, fail
            elif fail in ("same-size", "mtime-only", "ctime-only"):
                assert t.received == ["inspect"] and t.mdm.stat().st_ino == old_inode, fail
            return
        if fail in DENY_LOCAL:
            assert not t.seen, fail
        if fail in DENY_LOCAL + DENY_CREATE:
            assert not t.ops, fail
            if fail in DENY_CREATE:
                assert t.out.is_dir(), fail
                t.fail = ""
                assert t.dispatch() == 1 and not t.ops
                # Losing the reservation directory must not reset a spent grant.
                shutil.rmtree(t.out)
                assert t.dispatch() == 1 and not t.out.exists() and not t.ops
            return
        assert t.ops.count("create") == 1, fail
        if fail in DENY_ENABLE:
            assert "enable" not in t.ops, fail
        else:
            assert t.ops == ["create", "deliver", "enable", "disable"], fail
        if fail.startswith("final-"):
            assert not t.service["enabled"] and (t.out / "node1.closed").is_file()
            assert t.log.read_text().count("disabled-recovery-") == (0 if fail == "final-missing" else 2)
        elif fail.startswith("proof-"):
            assert not t.service["enabled"] and t.log.read_text().count("enrollment-proof-") == (
                0 if fail == "proof-missing" else 2
            )
        elif fail == "forged-closed":
            assert t.service["enabled"] is False and "disabled-recovery" not in t.log.read_text()
        elif fail in (
            "disable",
            "detached",
            "after",
            "ambiguous",
            "claim-drift",
            "device-change",
        ):
            assert not (t.out / "node1.closed").exists()
        else:
            receipt = json.loads((t.out / "node1.closed").read_bytes())
            assert receipt == dict(accepted=not fail, disabled=True, detached=True), fail
        if not fail:
            assert t.received == ["inspect", "isolate", "install", "verify"]
            assert t.saved.read_bytes() == t.original and t.mdm.read_bytes() != t.original
            log = (t.d / ".claude/hooks/ledger/guard-ledger.jsonl").read_text()
            assert "recovery-reserved" in log and "disabled-recovery-node1" in log
            assert t.dispatch("enroll") == t.dispatch("close") == t.dispatch("enroll", "node2") == 1
        if fail in ("disable", "detached", "after", "device-change"):
            assert t.service["enabled"] is (fail == "disable")
            assert t.dispatch() == 1 and t.ops.count("create") == 1
            t.fail = ""
            t.offset = 1201  # expiry stops admission, never a disable-only reconciliation
            receipt_path = t.out / "node1.issued"
            receipt_bytes = receipt_path.read_bytes()
            receipt_path.write_bytes(receipt_bytes + b" ")
            seen = t.seen.copy()
            assert t.dispatch("recover-close") == 1 and t.seen == seen
            receipt_path.write_bytes(receipt_bytes)
            t.fail = "close-race"
            ops = t.ops.copy()
            assert t.dispatch("recover-close") == 1 and t.ops == ops
            assert receipt_path.read_bytes() != receipt_bytes
            receipt_path.write_bytes(receipt_bytes)
            t.fail = ""
            assert t.dispatch("recover-close") == 0 and t.service["enabled"] is False
            assert t.ops.count("create") == t.ops.count("enable") == 1
            assert json.loads((t.out / "node1.closed").read_bytes())["accepted"] is False
        ops = t.ops.copy()
        assert t.dispatch() == 1 and t.dispatch("recover-close") == 1 and t.ops == ops, fail
        if fail != "late-trace":
            assert snapshot(t.base) == original
        if fail == "arm":
            assert not t.service["enabled"] and t.saved.stat().st_ino == old_inode
            assert t.mdm.stat().st_ino != old_inode


def progression():
    with tempfile.TemporaryDirectory() as raw:
        t = Trial(Path(raw).resolve(), "")
        baseline = snapshot(t.base)
        assert t.dispatch() == 0
        # The production pins are never touched. Only install the synthetic proof
        # in both components of the isolated dispatcher after a complete run.
        original_code = t.module.read_bytes()
        book = t.lib / base["DECL"]
        original_book = book.read_bytes()
        t.earlier[t.uuid] = t.service
        rejects = 0

        def refused(node="node2"):
            nonlocal rejects
            old = t.ops.copy()
            assert t.dispatch("enroll", node) == 1 and old == t.ops
            rejects += 1

        for which in ("book", "code"):
            t.adopt(which)
            refused()
            t.module.write_bytes(original_code)
            book.write_bytes(original_book)
        t.adopt()
        refused("node3")
        approved = t.latest()
        for file in (t.module, book):
            original = file.read_bytes()
            file.write_bytes(original.replace(approved.encode(), b"0" * 64))
            refused()
            file.write_bytes(original)
        # Changing BOTH trust pins to a different result must still fail.
        for file in (t.module, book):
            file.write_bytes(file.read_bytes().replace(approved.encode(), b"0" * 64))
        refused()
        for file in (t.module, book):
            file.write_bytes(file.read_bytes().replace(b"0" * 64, approved.encode()))
        for file in [*t.out.iterdir(), *t.base.glob("node1.*"), t.approval, t.base / "history-node1.json"]:
            original = file.read_bytes()
            file.write_bytes(original + b" ")
            refused()
            file.write_bytes(original)
        for marker in (
            "recovery-reserved-",
            "recovery-isolated-",
            "recovery-issued-",
            "disabled-recovery-",
            "enrollment-proof-",
        ):
            original = t.log.read_bytes()
            (line,) = [x for x in original.splitlines(keepends=True) if marker.encode() in x]
            t.log.write_bytes(original.replace(line, b""))
            refused()
            t.log.write_bytes(original + line)
            refused()
            t.log.write_bytes(original)
        t.service["enabled"] = True
        refused()
        t.service["enabled"] = False
        t.fail = "still-enabled"
        refused()
        t.fail = ""
        bad = t.base / "node1.activating"
        write(bad, {})
        refused()
        bad.unlink()
        other = t.base / "recovery-node2"
        other.mkdir()
        refused()
        other.rmdir()
        for n in ("node2", "node3", "node4", "node5"):
            assert t.follow(n) == 0, n
            assert t.ops == ["create", "deliver", "enable", "disable"] and not t.service["enabled"]
            assert snapshot(t.base) == baseline
            assert t.saved.lstat().st_ino == t.opaque and t.read_attempts == 0
            refused(n)
            if n == "node2":
                answer = next(
                    p
                    for p in t.base.glob("node2.*.observed")
                    if json.loads(p.read_bytes())["step"] == "after"
                )
                content = answer.read_bytes()
                changed = json.loads(content)
                changed["facts"]["hardware_bound"] = False
                answer.write_text(json.dumps(changed))
                refused("node3")
                answer.write_bytes(content)
        assert (
            len({json.loads(s)["rule"] for s in t.log.read_text().splitlines() if "enrollment-proof-" in s})
            == 5
        )
        print(
            f"PASS synthetic progression: recovery=1 sequential peers=4 linked proofs=5 rejected transitions={rejects}"
        )

    for case in (
        "forged-closed",
        "duplicate-device",
        "unhealthy",
        "reactivated-before",
        "reactivated-arm",
        "read-lost-arm",
    ):
        with tempfile.TemporaryDirectory() as raw:
            t = Trial(Path(raw).resolve(), "")
            assert t.dispatch() == 0
            t.adopt()
            assert t.follow("node2", case) == 1
            if case in ("unhealthy", "reactivated-before"):
                assert not t.ops
            elif case in ("reactivated-arm", "read-lost-arm"):
                assert t.ops == ["create", "deliver", "disable"] and not t.service["enabled"]
            else:
                assert t.ops == ["create", "deliver", "enable", "disable"] and not t.service["enabled"]
            assert t.log.read_text().count("enrollment-proof-") == 1
            if case.startswith(("reactivated-", "read-lost-")):
                next(iter(t.earlier.values()))["enabled"] = False
            # Even if the synthetic failed peer directory is lost, its reservation is spent.
            for p in t.base.glob("node2.*"):
                p.unlink()
            t.fail = ""
            t.ops = []
            assert t.dispatch("enroll", "node2") == 1 and not t.ops
    print(
        "PASS peer failures=6: false closure, duplicate device, unhealthy, reactivated before create/enable, missing state; no reissue"
    )


def close_without_admission():
    # Only the independently attributable new credential may be disabled after a crash.
    for missing in ("approval", "history", "first", "all"):
        with tempfile.TemporaryDirectory() as raw:
            t = Trial(Path(raw).resolve(), "disable")
            assert t.dispatch() == 1 and t.service["enabled"] is True
            t.fail = ""
            t.offset = 1201
            for kind, path in (
                ("approval", t.approval),
                ("history", t.base / "history-node1.json"),
                ("first", t.base / "node1.issued"),
            ):
                if missing in (kind, "all"):
                    path.unlink()
            original = snapshot(t.base)
            assert t.dispatch() == 1
            assert t.dispatch("recover-close") == 0 and not t.service["enabled"], missing
            assert t.ops == ["create", "deliver", "enable", "disable", "disable"]
            assert json.loads((t.out / "node1.closed").read_bytes()) == dict(
                accepted=False, disabled=True, detached=True
            )
            assert "enrollment-proof-" not in t.log.read_text()
            assert t.dispatch("enroll", "node2") == 1
            (t.out / "node1.closed").unlink()
            assert t.dispatch("recover-close") == 1 and t.ops.count("disable") == 2
            assert snapshot(t.base) == original and not t.read_attempts
    with tempfile.TemporaryDirectory() as raw:
        t = Trial(Path(raw).resolve(), "disable")
        assert t.dispatch() == 1 and t.service["enabled"]
        t.fail = ""

        def deny():
            ops = t.ops.copy()
            assert t.dispatch("recover-close") == 1 and ops == t.ops and t.service["enabled"]

        for p in (t.out / "reserved", t.out / "node1.claim", t.out / "node1.issued"):
            raw = p.read_bytes()
            p.unlink()
            deny()
            altered = json.loads(raw)
            if p.name == "reserved":
                altered["prior_id_sha256"] = digest(b"wrong")
            elif p.suffix == ".claim":
                altered["start"] -= 1
            else:
                altered["id"] = t.previous
            write(p, altered)
            deny()
            p.write_bytes(raw)
        log = t.log.read_bytes()
        for marker in (b"recovery-issued-", b"recovery-reserved-"):
            (line,) = [x for x in log.splitlines(keepends=True) if marker in x]
            t.log.write_bytes(log.replace(line, b""))
            deny()
            t.log.write_bytes(log + line)
            deny()
            t.log.write_bytes(log)
        t.fail = "account"
        deny()
        t.fail = ""
        original = t.service["name"]
        t.service["name"] = "different"
        deny()
        t.service["name"] = original
        assert t.dispatch("recover-close") == 0 and not t.service["enabled"]
    print("PASS close-only: admission losses=4 attribution refusals=12 no acceptance or replay")


def linux_no_replace():
    if sys.platform != "linux":
        return
    ns = {}
    exec(api["RECOVERY_RECEIVE"].split("try:main()")[0], ns)
    with tempfile.TemporaryDirectory() as tmp:
        a, b = (Path(tmp) / name for name in ("src", "dst"))
        a.mkdir()
        b.mkdir()
        before = (a.stat().st_ino, b.stat().st_ino)
        try:
            ns["isolate"](a, b)
        except ValueError:
            assert before == (a.stat().st_ino, b.stat().st_ino)
        else:
            raise AssertionError("existing destination replaced")
        print("PASS Linux RENAME_NOREPLACE: both directory inodes retained")


def mutations():
    # An unrelated exit 1 must not pass. Check the exact boundary crossed in the mutant.
    def crossed(t, point):
        if point == "identity":
            return bool(t.seen)
        if point == "inspect":
            return "inspect" in t.received
        if point == "left-enabled":
            return "enable" in t.ops and "disable" not in t.ops and t.service["enabled"]
        return point in t.ops

    arm = "expected = dict(expected, prior_unused_confirmed=True, issued_unused_confirmed=True)"
    cases = [
        ("self-edited", "require(sha256(raw).hexdigest() == RECOVERY_APPROVAL)", "require(True)", "identity"),
        ("tamper", 'require(digest.hexdigest() == approval["first_sha256"])', "require(True)", "identity"),
        ("partial", 'coverage="full-token-lifecycle"', 'coverage=history["coverage"]', "identity"),
        ("activation-history", "activations=0,", 'activations=history["activations"],', "identity"),
        ("unknown-use", "uses=0,", 'uses=history["uses"],', "identity"),
        ("renewal-history", "renewals=0,", 'renewals=history["renewals"],', "identity"),
        ("prior-use", 'and old["last_seen_at"] is None', "", "inspect"),
        ("old-field-absent", 'and old["last_seen_at"] is None', "", "inspect"),
        ("omitted-last-seen", 'require(row["last_seen_at"] is None)', "require(True)", "deliver"),
        (
            "unknown-prior",
            "prior_unused_confirmed=True,\n                incident=custody(self),",
            "incident=custody(self),",
            "create",
        ),
        ("unknown-arm-prior", arm, "expected = dict(expected, issued_unused_confirmed=True)", "enable"),
        ("unknown-new", arm, "expected = dict(expected, prior_unused_confirmed=True)", "enable"),
        (
            "forged-closed",
            "def pending_disable(self):\n        return True",
            "def pending_disable(self):\n        return super().pending_disable()",
            "left-enabled",
        ),
    ]
    for case, guard, change, point in cases:
        with tempfile.TemporaryDirectory() as tmp:
            t = Trial(Path(tmp).resolve(), case)
            assert t.dispatch() == 1 and not crossed(t, point), case
        with tempfile.TemporaryDirectory() as tmp:
            t = Trial(Path(tmp).resolve(), case)
            src = t.module.read_text()
            assert src.count(guard) == 1, case
            t.module.write_text(src.replace(guard, change))
            t.dispatch()
            assert crossed(t, point), (case, point, t.ops)
    print(f"PASS recovery mutations: {len(cases)} guarded and mutated boundary pairs")


if __name__ == "__main__":
    assert __debug__
    progression()
    test("")
    for failure in DENY_LOCAL + PREFLIGHT + DENY_CREATE + DENY_ENABLE + DENY_ACCEPT:
        test(failure)
    close_without_admission()
    linux_no_replace()
    mutations()
    print(
        f"PASS recovery: local={len(DENY_LOCAL)} preflight={len(PREFLIGHT)} before_create={len(DENY_CREATE)} before_enable={len(DENY_ENABLE)} before_accept={len(DENY_ACCEPT)}"
    )
    print("PASS one follow-up, originals unchanged, peer blocked, no repeat, closure only, private ledger")
    print("PASS quarantine: opaque inode retained, no content reads, no restore on failure")
    print("isolation=" + ("linux-noreplace" if sys.platform == "linux" else "fixture-only"))
