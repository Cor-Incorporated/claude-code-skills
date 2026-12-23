"""Exercise the actual recipe dispatcher against synthetic CLI + SSH only."""

import contextlib
import hashlib
import io
import json
import os
import plistlib
import resource
import runpy
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts/lib"
CODE = LIB / "linux_enrollment.py"
M = runpy.run_path(str(CODE))
SECRET = "fixture<&>" + uuid4().hex
CID = uuid4().hex
NAME = M["RECIPE"]
REPO = "Example/consumer"
NODES = ("node1", "node2", "node3", "node4", "node5")
ARGS = ["--recipe", NAME, "CF_LINUX_ENROLLMENT", REPO]
DECL = "secret-verify-recipes.json"


def make(d):
    files = {}
    for i in range(7):
        path = d / str(i)
        path.write_bytes(b"fixture-only")
        path.chmod(0o600)
        files[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    t = dict(
        operator="example@invalid.test",
        profile="example-issuer",
        account="example",
        cli=list(files)[:2],
        home=str(d),
        directory=str(d),
        pins=files,
        organization="example-team",
        version=2,
        repo=REPO,
        hosts={
            n: [n, "example", "arm64" if n in ("node4", "node5") else "amd64", n, "192.0.2." + str(i + 1)]
            for i, n in enumerate(NODES)
        },
        sha256=dict(arm64="arm", amd64="amd"),
    )
    path = d / "enrollment6-review-target.json"
    M["private_json"](path, t)
    (d / "issuer-run").mkdir(mode=0o700)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return t, digest


def args(d, node="node1", action="enroll"):
    return ARGS + ["--repo-dir", str(d), "--param", "node=" + node, "--param", "action=" + action]


def process_boundary():
    # Exercise the real process wrapper; the lifecycle fixture replaces it.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    for command in ("echo '[]'; echo x >&2", "echo '[]'; exit 1", "exit 0"):
        try:
            M["call"](["/bin/sh", "-c", command], {})
        except ValueError:
            continue
        raise AssertionError("unclean CLI output")
    assert M["call"](["/bin/sh", "-c", "echo '[]'"], {}) == b"[]\n"
    print("PASS real subprocess boundary: stderr, nonzero exit and empty output rejected")


def entry(tmp):
    d = tmp / "cli"
    d.mkdir()
    _, digest = make(d)
    for r in (
        "scripts/register-secret-verified.sh",
        "scripts/lib/secret_recipes.py",
        "scripts/lib/slack_oauth_code.py",
        "scripts/lib/linux_enrollment.py",
        "scripts/lib/linux_enrollment_session.py",
        "scripts/lib/linux_enrollment_receiver.py",
        "scripts/lib/" + DECL,
        "hooks/lib/aidd-ledger.sh",
    ):
        (d / r).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / r, d / r)
    book = d / "scripts/lib" / DECL
    source = d / "scripts/lib/linux_enrollment.py"
    for f in (book, source):
        assert f.read_text().count(M["TARGET"]) == 1
        f.write_text(f.read_text().replace(M["TARGET"], digest))
    ledger = d / "ledger.jsonl"

    def invoke(argv, expected):
        p = subprocess.run(
            ["bash", str(d / "scripts/register-secret-verified.sh"), *argv],
            input=SECRET.encode(),
            capture_output=True,
            env=dict(PATH=os.environ["PATH"], HOME=str(d), AIDD_LEDGER_PATH=str(ledger), TMPDIR=str(d)),
            timeout=10,
        )
        assert SECRET.encode() not in p.stdout + p.stderr
        assert p.returncode == expected, (expected, p.returncode)
        assert (b"OFFLINE" in p.stdout) == (expected == 0)
        assert not list(d.glob("register-secret.*"))

    good = args(d) + ["--dry-run"]
    invoke(good, 0)
    for extra in (["--env", "another"], ["--param", "node=node5"], ["--dry-run"], ["--param", "cmd=other"]):
        invoke(good + extra, 1)
    invoke(args(d, "mac") + ["--dry-run"], 1)
    invoke(args(d, action="rotate") + ["--dry-run"], 1)
    invoke(args(d, action="recover"), 1)
    invoke(args(d, action="recover-close"), 1)
    invoke([s if s != REPO else "Other/else" for s in good], 1)
    assert SECRET not in ledger.read_text()
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    assert rows[0]["decision"] == "allow" and rows[-1]["decision"] == "deny"
    book.write_text(book.read_text().replace(digest, "f" * 64))
    invoke(good, 1)
    book.write_text(book.read_text().replace("f" * 64, digest))
    source.write_text(source.read_text().replace(digest, "a" * 64))
    invoke(good, 1)
    print("PASS shell dispatcher, isolated ledger and two one-sided pin mutations")


class Fake:
    @property
    def label(self):
        return "enroll6-" + self.node

    def __init__(self, d, node, fail):
        self.d, self.node, self.fail = d, node, fail
        self.t, self.pin = make(d)
        self.service = None
        self.ops = []
        self.closure_read = []
        self.uuid = str(uuid4())
        self.base = d / "issuer-run"

    def call(self, args, env, data=b"", timeout=25):
        assert SECRET not in repr((args, env)) and CID not in repr((args, env))
        if args[0] == "/usr/bin/ssh":
            alias, user, arch, host, ip = self.t["hosts"][self.node]
            assert "StrictHostKeyChecking=yes" in args and "ClearAllForwardings=yes" in args
            if "-G" in args:
                assert args[-1] == alias and not data
                return (
                    "hostname " + ("wrong" if self.fail == "peer" else ip) + "\nuser example\nport 22\n"
                ).encode()
            self.ops.append("deliver")
            assert args[-2] == alias and self.service["enabled"] is False
            cmd = shlex.split(args[-1])
            assert cmd[:6] == ["/usr/bin/sudo", "-n", "/usr/bin/python3", "-I", "-B", "-c"]
            assert cmd[7:] == [
                host,
                user,
                arch,
                ip,
                "enroll6-" + self.node + "-posture",
                self.t["organization"],
            ]
            compile(cmd[6], "<receiver>", "exec")
            obj = plistlib.loads(b'<plist version="1.0">' + data + b"</plist>")
            assert obj == dict(
                organization_configs={"example-team": dict(hardware_backed_registration=True)},
                configs=[
                    dict(
                        organization="example-team",
                        display_name=cmd[-2],
                        service_mode="postureonly",
                        auth_client_id=CID,
                        auth_client_secret=SECRET,
                    )
                ],
            )
            if self.fail == "delivery":
                raise ValueError(SECRET)
            return b"MDM_PRIVATE_OK\n"
        assert not data and args[:2] == self.t["cli"] and env["CLOUDFLARE_AUTH_USE_KEYRING"] == "true"
        assert "CLOUDFLARE_API_TOKEN" not in env
        cmd = args[2:]
        profile = self.t["profile"]
        if cmd == ["auth", "list"]:
            return json.dumps([dict(name=profile, boundDirectories=[])]).encode()
        if cmd == ["auth", "whoami", "--profile", profile, "--json"]:
            scopes = list(M["SCOPES"]) + ["offline_access"]
            if self.fail == "scope":
                scopes.append("unrelated")
            return json.dumps(
                dict(
                    profile=dict(name=profile, source="--profile", overridden=False),
                    email=self.t["operator"],
                    accounts=[dict(id="bad" if self.fail == "account" else self.t["account"])],
                    scopes=scopes,
                    authenticated=True,
                    tokenValid=True,
                )
            ).encode()
        assert env["CLOUDFLARE_ACCOUNT_ID"] == self.t["account"]
        assert cmd[:3] == ["zero-trust", "access", "service-tokens"] and cmd[-2:] == ["--profile", profile]
        op = cmd[3]
        name = self.label + "-only"
        if op == "list":
            assert cmd[4:-2] == ["--name", name, "--quiet"], "list-pagination"
            return b"[{}]" if self.fail == "duplicate" else b"[]"
        if op == "create":
            self.ops.append("create")
            assert self.service is None and cmd[4:-2] == [
                "--name",
                name,
                "--duration",
                "15m",
                "--enabled=false",
            ]
            if self.fail == "ambiguous":
                raise TimeoutError(SECRET)
            expiry = datetime.fromtimestamp(time.time() + (20 if self.fail == "late" else 899), timezone.utc)
            self.service = dict(
                id=self.uuid,
                name=name,
                duration="15m",
                client_id=CID,
                enabled=False,
                created_at=datetime.now(timezone.utc).isoformat(),
                expires_at=expiry.isoformat(),
                client_secret_version=1,
            )
            return json.dumps(
                dict(result=dict(self.service, client_secret=SECRET), success=True, errors=[])
            ).encode()
        assert cmd[4] == self.uuid
        if op == "update":
            assert cmd[5:-2] in (["--name", name, "--enabled=true"], ["--name", name, "--enabled=false"])
            state = cmd[-3] == "--enabled=true"
            self.ops.append("enable" if state else "disable")
            if state or self.fail not in ("disable", "drift-ignore"):
                self.service["enabled"] = state
            if state and self.fail == "lost":
                raise TimeoutError(SECRET)
        else:
            assert op == "get" and len(cmd) == 7
        row = self.service.copy()
        if self.fail == "mismatch":
            row["client_id"] = "different"
        if self.fail in ("version-drift", "drift-ignore") and "enable" in self.ops:
            row["client_secret_version"] = 2
        if self.fail == "duration-drift" and "enable" in self.ops:
            row["duration"] = "different"
        return json.dumps(row).encode()

    def write(self, path, obj):
        M["private_json"](path, obj)
        if path.suffix != ".request":
            return
        phase = obj["step"]
        common = dict(
            profile=self.label + "-posture",
            mode="postureonly",
            os="linux",
            mode_switch=False,
            token_ids=[self.uuid],
        )
        ok = dict(common, registration_delta=1, match=True, hardware_bound=True, old_healthy=True, unexpected=0)
        facts = {
            "before": dict(
                package_sha256=self.t["sha256"][self.t["hosts"][self.node][2]],
                tpm2=True,
                input_logged=False,
                old_healthy=True,
                no_reload_pending=True,
                new_mdm=True,
                policy_ids=[],
                company_scope_confirmed=True,
            ),
            "profile": dict(common, policy_ids=[]),
            "arm": dict(
                common, action="Service Auth", include=[self.uuid], other_policy_ids=[], mdm_private=True
            ),
            "registration": ok,
            "detached": dict(policy_ids=[], unexpected=0),
            "after": dict(ok, policy_ids=[]),
        }[phase]
        if phase == "registration":
            assert self.service["enabled"] is True
            if self.fail == "interrupt":
                raise KeyboardInterrupt()
            if self.fail == "term":
                signal.raise_signal(signal.SIGTERM)
        if phase in ("detached", "after") and self.fail not in ("disable", "drift-ignore"):
            assert self.service["enabled"] is False
        if self.fail == phase:
            facts["unexpected"] = 1
        if phase == "profile" and self.fail == "profile-id":
            facts["token_ids"] = [str(uuid4())]
        receipt = dict(obj, facts=facts, observed_at=time.time() - (61 if self.fail == "stale" else 0))
        if self.fail == "replay":
            receipt["challenge"] = "wrong"
        M["private_json"](path.with_suffix(".observed"), receipt)

    def exercise(self, action="enroll"):
        target = runpy.run_path(str(CODE))["execute"].__globals__
        target.update(TARGET=self.pin, call=self.call, private_json=self.write)
        session = target["Session"]
        session.__init__.__globals__.update(call=self.call, private_json=self.write)
        get_tokens = session.tokens
        seen = self.closure_read

        class Receipt(dict):
            def __getitem__(self, key):
                value = super().__getitem__(key)
                if key == "enabled":
                    seen.append(value)
                return value

        def track_read(job, *cmd):
            row = get_tokens(job, *cmd)
            if cmd[0] == "get" and "disable" in self.ops:
                return Receipt(row)
            return row

        session.tokens = track_read
        o = io.StringIO()
        with (
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.d),
                    "AIDD_SECRET_LEDGER_LIB": str(ROOT / "hooks/lib/aidd-ledger.sh"),
                    "AIDD_LEDGER_PATH": str(self.d / "ledger"),
                },
            ),
            contextlib.redirect_stdout(o),
            contextlib.redirect_stderr(o),
        ):
            dispatcher = runpy.run_path(str(LIB / "secret_recipes.py"))
            namespace = dispatcher["main"].__globals__
            book = json.loads((LIB / DECL).read_text())
            book["recipes"][NAME]["target_sha256"] = self.pin
            current = self.d / "book.json"
            current.write_text(json.dumps(book))
            namespace["RECIPES"] = str(current)
            with patch.object(
                runpy, "run_path", side_effect=lambda path: target if Path(path) == CODE else None
            ):
                rc = dispatcher["main"](args(self.d, self.node, action))
        assert SECRET not in o.getvalue() and CID not in o.getvalue()
        for p in self.d.rglob("*"):
            if p.is_file():
                assert SECRET.encode() not in p.read_bytes() and CID.encode() not in p.read_bytes()
        return rc


def exercise(node, fail=""):
    with tempfile.TemporaryDirectory() as td:
        f = Fake(Path(td).resolve(), node, fail)
        result = f.exercise()
        if not fail:
            assert result == 0 and f.ops == ["create", "deliver", "enable", "disable"], "success"
            assert f.exercise() == 1 and f.ops.count("create") == 1
            assert json.loads((f.base / (node + ".closed")).read_bytes())["accepted"] is True
        else:
            assert result == 1, fail
            if fail in ("scope", "account", "before", "peer", "duplicate", "stale", "replay"):
                assert not f.ops, fail
            if fail in ("ambiguous", "late", "mismatch", "profile", "profile-id"):
                assert f.ops == ["create"], fail
            if fail in ("delivery", "arm"):
                assert "enable" not in f.ops, fail
            if fail in ("registration", "interrupt", "term", "disable", "lost", "detached", "after"):
                assert f.ops == ["create", "deliver", "enable", "disable"], fail
                assert any(json.loads(p.read_bytes())["step"] == "detached" for p in f.base.glob("*.request"))
            if fail == "late":
                assert (f.base / (node + ".issued")).is_file()
            if fail in ("version-drift", "duration-drift", "drift-ignore"):
                assert f.ops == ["create", "deliver", "enable", "disable"], fail
                assert f.closure_read == [fail == "drift-ignore"], fail
                assert f.service["enabled"] is (fail == "drift-ignore")
                assert not (f.base / (node + ".closed")).exists()
            if fail == "disable":
                assert not (f.base / (node + ".closed")).exists()
                f.fail = ""
                assert f.exercise("close") == 0 and f.ops[-1] == "disable"
                assert f.ops.count("create") == 1 and f.ops.count("enable") == 1
            if fail == "ambiguous":
                assert f.exercise() == 1 and f.ops == ["create"]
                f.node = "node5"
                assert f.exercise() == 1 and f.ops == ["create"]


if __name__ == "__main__":
    assert __debug__
    process_boundary()
    with tempfile.TemporaryDirectory() as td:
        entry(Path(td).resolve())
    for n in NODES:
        exercise(n)
    failures = "scope account before peer duplicate stale replay ambiguous late mismatch profile profile-id arm delivery lost registration interrupt term disable detached after version-drift duration-drift drift-ignore".split()
    for k in failures:
        exercise("node1", k)
    print(
        "PASS simulated "
        + str(len(NODES))
        + " destinations, "
        + str(len(failures))
        + " refusals, interrupted activation, close-only recovery and secret confinement"
    )
