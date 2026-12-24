"""Exercise the real recipe + audit writer with transient test keys and a fake transport."""

import json
import runpy
import shutil
import subprocess
import tempfile
import time
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

cases = runpy.run_path(str(Path(__file__).with_name("linux_incident_evidence_cases.py")))
fixture = cases["fixture"]
lib = fixture["base"]["LIB"]
fp = cases["fp"]
write = cases["write"]
run = subprocess.run


def save(path, body):
    with path.open("xb") as stream:
        path.chmod(0o600)
        stream.write(body)
    return sha256(body).hexdigest()


def load(path):
    return json.loads(path.read_bytes())


def keygen(*args, body=None):
    p = run(
        ["/usr/bin/ssh-keygen", *args],
        input=body,
        capture_output=True,
        env={"PATH": "/usr/bin:/bin"},
        check=True,
    )
    return p.stdout


class Flow(fixture["Trial"]):
    def setup(self, key):
        self.key = key
        self.incident = self.d / "incident-review"
        folder = self.d / "draft"
        self.incident.rename(folder)
        self.incident.mkdir(mode=0o700)
        folder.rename(self.incident / "0")
        self.folder = self.incident / "0"
        self.index = 0
        self.rows = []
        self.devices = []
        self.observation = load(self.folder / "stage-0.json")["observation"]
        self.ids = [self.previous]
        self.g = load(self.folder / "decision.json")
        if self.fail == "short-decision":
            self.g["valid_until"] = int(time.time()) + 1799
        pub = b" ".join(key.with_suffix(".pub").read_bytes().split()[:2]) + b"\n"
        self.g["examiner_key_sha256"] = save(self.incident / "examiner.pub", pub)
        self.decision_pin = sha256(json.dumps(self.g, sort_keys=True).encode()).hexdigest()
        self.observation.update(current_decision=self.decision_pin, previous=self.decision_pin)
        self.module.write_text(
            self.module.read_text().replace(
                "INCIDENT_DECISION = None", "INCIDENT_DECISION = " + repr(self.decision_pin)
            )
        )
        book = self.lib / "secret-verify-recipes.json"
        doc = load(book)
        if self.fail == "recipe-only":
            self.module.write_bytes((lib / "linux_enrollment.py").read_bytes())
        doc["recipes"][fixture["base"]["NAME"]]["incident_decision_sha256"] = (
            None if self.fail == "code-only" else self.decision_pin
        )
        book.write_text(json.dumps(doc))
        for name in ("linux_incident_flow.py", "linux_incident_evidence.py"):
            shutil.copyfile(lib / name, self.lib / name)
        self.snapshot()

    def sign(self, domain, data, path):
        sig = keygen("-Y", "sign", "-f", str(self.key), "-n", "linux-incident-" + domain, body=data)
        save(path, sig)

    def snapshot(self):
        for name in ("decision.json", "snapshot.json", "stage-" + str(self.index) + ".json"):
            (self.folder / name).unlink(missing_ok=True)
        write(self.folder / "decision.json", self.g)
        write(self.folder / f"stage-{self.index}.json", dict(observation=self.observation))
        self.chain_parent = fp([self.observation["previous"], fp(self.observation)])
        self.decision_pin = self.observation["current_decision"]
        hashes = [
            sha256((self.folder / f"stage-{i}.json").read_bytes()).hexdigest() for i in range(self.index + 1)
        ]
        path = self.folder / "snapshot.json"
        write(path, dict(decision=self.decision_pin, accepted_prefix=self.index, evidence=hashes))
        self.sign("review", path.read_bytes(), self.incident / f"{self.index}.sig")

    def new_sources(self, folder, row):
        for side in ("host", "cloud"):
            data = uuid4().bytes
            row[side]["origin"] = save(folder / (sha256(data).hexdigest() + ".source"), data)

    def prepare_open(self):
        folder = self.base / ("incident-" + self.node)
        self.opened = row = deepcopy(self.observation)
        row.update(observed_at=time.time(), previous=self.chain_parent)
        row["cloud"]["disabled_ids"] = sorted(self.ids + [self.uuid])
        row["host"]["state"] = "isolated-never-restore"
        self.new_sources(folder, row)
        doc = dict(
            node=self.node,
            tpm=self.g["tpm"][self.node],
            host=fp(self.t["hosts"][self.node]),
            receipt=load((self.out if not self.index else self.base) / (self.node + ".issued")),
            profile=self.label + "-posture",
            observation=row,
        )
        if self.fail == "old-open":
            row["observed_at"] -= 1
        if self.fail == "pending-session":
            row["cloud"]["sessions"] = ["unresolved"]
        if self.fail == "wrong-machine":
            doc["tpm"] = fp("other")
        write(folder / "open.json", doc)
        self.sign(
            "review" if self.fail == "cross-domain" else "open",
            (folder / "open.json").read_bytes(),
            folder / "open.sig",
        )

    def _recovery_prerequisites(self):
        obj = super()._recovery_prerequisites()
        del obj["prior_unused_confirmed"]
        return dict(obj, prior_history="unknown", containment=self.chain_parent)

    def _profile_facts(self, path, step):
        facts = super()._profile_facts(path, step)
        if step == "arm":
            del facts["prior_unused_confirmed"]
            facts.update(prior_history="unknown", containment=self.chain_parent)
        return facts

    def _peer_facts(self, step, node):
        result = super()._peer_facts(step, node)
        if step == "before":
            result["previous_sha256"] = self.chain_parent
        return result

    def call(self, args, env, data=b"", timeout=25):
        raw = super().call(args, env, data, timeout)
        if self.fail == "skew" and "create" in args:
            request = load(self.out / "node1.claim")["start"]
            before = self.before_at
            self.skewed = request - min(0.1, (request - before) / 2)
            assert before < self.skewed < request
            self.service["created_at"] = datetime.fromtimestamp(self.skewed, timezone.utc).isoformat()
            result = json.loads(raw)
            result["result"].update(self.service)
            return json.dumps(result).encode()
        return raw

    def write(self, path, obj):
        super().write(path, obj)
        if path.suffix == ".closed" and self.fail in ("late-open-loss", "late-ticket-loss"):
            leaf = "ticket" if self.fail == "late-ticket-loss" else "open.sig"
            (self.base / ("incident-" + self.node) / leaf).unlink()
        if path.suffix == ".request" and obj["step"] == "recovery-before" and self.fail == "skew":
            self.before_at = load(path.with_suffix(".observed"))["observed_at"]
        if path.suffix == ".request" and obj["step"] == "profile":
            if self.fail == "skew":
                p = path.with_suffix(".observed")
                response = load(p)
                response["observed_at"] = (self.skewed + load(self.out / "node1.claim")["start"]) / 2
                p.write_text(json.dumps(response))
            self.prepare_open()
        if path.suffix == ".request" and obj["step"] == "arm" and self.fail == "reverse-arm":
            p = path.with_suffix(".observed")
            response = load(p)
            response["observed_at"] -= 3
            p.write_text(json.dumps(response))
        if path.suffix == ".activating" and self.fail == "last-change":
            (self.folder / "stage-0.json").write_bytes(b"{}")

    def _audit_call(self, real, cmd, **kwargs):
        if cmd[0] == "/usr/bin/ssh-keygen":
            assert cmd[1:3] == ["-Y", "verify"]
            return real(cmd, **kwargs)
        if self.fail == "reconcile-gap" and "incident-reconciled-" in json.loads(cmd[5])["rule"]:
            return subprocess.CompletedProcess(cmd, 0)
        return super()._audit_call(real, cmd, **kwargs)

    def accept(self):
        files = self.out if not self.index else self.base
        assert load(files / (self.node + ".closed")) == dict(disabled=True, detached=True, accepted=True)
        rec = load(files / (self.node + ".issued"))
        self.ids.append(self.uuid)
        dev = sha256(self.node.encode()).hexdigest()
        self.devices.append(dev)
        folder = self.incident / str(self.index + 1)
        shutil.copytree(self.folder, folder)
        self.folder = folder
        for p in (self.base / ("incident-" + self.node)).glob("*.source"):
            shutil.copyfile(p, folder / p.name)
            (folder / p.name).chmod(0o600)
        origin = uuid4().bytes
        witness = save(folder / (sha256(origin).hexdigest() + ".source"), origin)
        acceptance = dict(
            observed_at=time.time(),
            proof=self.latest(),
            reviewer=self.g["roles"]["examiner"],
            node=self.node,
            host=fp(self.t["hosts"][self.node]),
            tpm=self.g["tpm"][self.node],
            registration=dev,
            hardware_bound=True,
            disabled_id=self.uuid,
            client_hash=rec["client_hash"],
            policy_ids=[],
            unexpected=[],
            route_changes=[],
            legacy_verified=True,
            unapproved_access=False,
            independent_readback=witness,
        )
        step = folder / f"stage-{self.index}.json"
        step.unlink()
        write(step, dict(observation=self.observation, acceptance=acceptance, preopen=self.opened))
        self.observation = deepcopy(self.opened)
        self.observation.update(
            previous=fp([self.latest(), sha256(step.read_bytes()).hexdigest()]), observed_at=time.time()
        )
        self.observation["cloud"]["device_delta"] = sorted(self.devices)
        self.new_sources(folder, self.observation)
        self.index += 1
        self.snapshot()
        self.earlier[self.uuid] = self.service
        self.node = self.g["order"][min(self.index, 4)]
        self.uuid = str(uuid4())
        self.service = None


def for_case(root, key, fail):
    t, _ = cases["prepare"](root, 0, "audit-missing")
    t.__class__ = Flow
    t.fail = fail
    t.setup(key)
    return t


def exercise(key, fail):
    with tempfile.TemporaryDirectory() as path:
        t = for_case(Path(path).resolve(), key, fail)
        original = fixture["snapshot"](t.base)
        try:
            if fail == "short-decision":
                assert t.dispatch("incident-review") == 1 and not t.ops
                assert t.dispatch("incident-enroll") == 1 and not t.ops
                assert not (t.base / "incident-node1").exists()
                return
            if fail in ("code-only", "recipe-only"):
                assert t.dispatch("incident-review") == 1 and not t.ops
                assert t.dispatch("incident-enroll") == 1 and not t.ops
                return
            if fail == "signature":
                (t.incident / "0.sig").write_bytes(b"invalid")
                assert t.dispatch("incident-review") == 1 and not t.ops, fail
                return
            assert t.dispatch("incident-enroll") == 1 and not t.ops
            assert t.dispatch("incident-review") == 0, (fail, t.steps, t.ops)
            assert t.dispatch("incident-review") == 1
            for old in ("enroll", "close", "recover", "recover-close"):
                assert t.dispatch(old) == 1
            if fail in ("reconcile-gap", "proof-missing"):
                if fail == "reconcile-gap":
                    t.fail = "disable"
                    assert t.dispatch("incident-enroll") == 1 and t.service["enabled"]
                    t.fail = fail
                    assert t.dispatch("incident-close") == 1
                else:
                    assert t.dispatch("incident-enroll") == 1
                    assert "incident-closed-" in t.log.read_text()
                closed = t.out / "node1.closed"
                saved = closed.read_bytes()
                assert load(closed)["accepted"] is (fail == "proof-missing")
                assert not t.service["enabled"] and "detached" in t.steps
                assert "enrollment-proof-" not in t.log.read_text()
                ops = list(t.ops)
                assert t.dispatch("incident-close") == 1 and t.ops == ops
                assert t.dispatch("incident-enroll", "node2") == 1 and t.ops == ops
                assert closed.read_bytes() == saved
                return
            if fail in ("closed-lost", "reconciled-lost"):
                if fail == "reconciled-lost":
                    t.fail = "disable"
                    assert t.dispatch("incident-enroll") == 1 and t.service["enabled"]
                    t.fail = ""
                    assert t.dispatch("incident-close") == 0
                else:
                    assert t.dispatch("incident-enroll") == 0
                closed = t.out / "node1.closed"
                assert load(closed)["accepted"] is (fail == "closed-lost")
                closed.unlink()
                ops = list(t.ops)
                assert t.dispatch("incident-close") == 1
                assert t.ops == ops and not closed.exists(), fail
                return
            if fail in ("ticket-lost", "issue-lost", "conflicting-close"):
                assert t.dispatch("incident-enroll") == 0
                t.accept()
                if fail == "ticket-lost":
                    (t.base / "incident-node1" / "ticket").unlink()
                elif fail == "conflicting-close":
                    (line,) = (
                        s for s in t.log.read_bytes().splitlines(keepends=True) if b"incident-closed-" in s
                    )
                    with t.log.open("ab") as log:
                        log.write(line.replace(b"incident-closed-", b"incident-reconciled-"))
                else:
                    lines = t.log.read_bytes().splitlines(keepends=True)
                    t.log.write_bytes(b"".join(line for line in lines if b"incident-issued-" not in line))
                assert t.dispatch("incident-review", t.node) == 1
                assert t.dispatch("incident-enroll", t.node) == 1 and t.ops.count("create") == 1
                return
            if fail:
                assert t.dispatch("incident-enroll") == 1, fail
                assert "detached" in t.steps and "create" in t.ops, (fail, t.steps, t.ops)
                if fail.startswith("late-"):
                    assert "enable" in t.ops and "enrollment-proof-" not in t.log.read_text()
                if fail == "skew":
                    assert "profile" in t.steps and "deliver" not in t.ops and "enable" not in t.ops
                if fail == "disable":
                    assert t.service["enabled"]
                    shutil.rmtree(t.incident)
                    t.fail = ""
                    assert t.dispatch("incident-close") == 0
                    assert not load(t.out / "node1.closed")["accepted"]
                elif fail in (
                    "pending-session",
                    "cross-domain",
                    "wrong-machine",
                    "last-change",
                    "old-open",
                    "reverse-arm",
                ):
                    assert "enable" not in t.ops
                assert not t.service["enabled"]
                assert t.dispatch("incident-enroll") == 1 and t.ops.count("create") == 1
                return
            for i in range(5):
                with patch.dict(fixture["base"]["Fake"].call.__globals__, CID=uuid4().hex):
                    assert t.dispatch("incident-enroll", t.node) == 0, (i, t.ops, t.steps)
                    assert not t.service["enabled"]
                    assert t.dispatch("incident-enroll", t.node) == 1
                    t.accept()
                    assert t.dispatch("incident-review", t.node) == 0, ("next", i, t.steps)
            assert t.dispatch("incident-enroll", t.node) == 1
            assert t.ops.count("create") == t.ops.count("enable") == t.ops.count("disable") == 5
        finally:
            assert not t.read_attempts and fixture["snapshot"](t.base) == original


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "fixture"
        keygen("-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(key))
        for case in (
            "",
            "short-decision",
            "code-only",
            "recipe-only",
            "late-open-loss",
            "late-ticket-loss",
            "skew",
            "reconcile-gap",
            "proof-missing",
            "conflicting-close",
            "closed-lost",
            "reconciled-lost",
            "issue-lost",
            "ticket-lost",
            "old-open",
            "reverse-arm",
            "signature",
            "cross-domain",
            "wrong-machine",
            "pending-session",
            "last-change",
            "disable",
            "lost",
        ):
            exercise(key, case)
    print(
        "PASS dispatcher: 5 synthetic acceptances, signed reviews, single reservations, independent close and no reissue"
    )
