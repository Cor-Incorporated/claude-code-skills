"""Guarded and single-mutation tests for recovery and subsequent enrollment."""

import fcntl
import json
import runpy
import shutil
import sys
import tempfile
from pathlib import Path

fixture = runpy.run_path(str(Path(__file__).with_name("linux_recovery_fixture.py")))
Trial = fixture["Trial"]
base = fixture["base"]
api = fixture["api"]
snapshot = fixture["snapshot"]
digest = fixture["digest"]
write = fixture["write"]

DENY_LOCAL = (
    "not-adopted missing self-edited book-only code-only expired other-node unclosed activated "
    "not-disabled attached foreign-profile tamper ledger-unavailable redirect locked peer-open "
    "peer-failed peer-recovery already-accepted late-arm interrupted no-review claimed-timeout old-decision prior-denied failures-unknown different-counts coverage-gap future-report missing-denials partial unknown-use activation-history renewal-history bad-order wrong-report changed-report missing-report"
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
LATE_DAMAGE = [
    f"{stage}-{marker}-{fault}"
    for stage in ("postverify", "preenable")
    for marker in ("reserved", "isolated", "issued")
    for fault in ("missing", "duplicate")
]
DENY_ENABLE = (
    LATE_DAMAGE
    + (
        "ambiguous omitted-last-seen policy response-lost arm after-swap custody-drift late-trace "
        "claim-drift activation-drift late-edit expired-while-waiting used-new unknown-arm-prior unknown-new stale-arm "
        "changed-answer changed-request issued-missing issued-duplicate"
    ).split()
)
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
        check_delivery(t, fail)
        if fail in ("disable", "detached", "after", "device-change"):
            check_close_retry(t, fail)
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
        rejects = 0

        def refused(node="node2"):
            nonlocal rejects
            old = t.ops.copy()
            assert t.dispatch("enroll", node) == 1 and old == t.ops
            rejects += 1

        check_adoption(t, refused)
        check_proof_integrity(t, refused)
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

    check_failed_peer()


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
    check_disable_attribution()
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

    cases = boundary_cases()
    for case, guard, change, point in cases:
        check_mutation(case, guard, change, point, crossed)
    print(f"PASS recovery mutations: {len(cases)} guarded and mutated boundary pairs")


def immediate_guard():
    return (
        "preenable-issued-missing",
        "self.verify_markers()\n                require(not os.path.lexists(self.closed))",
        "require(not os.path.lexists(self.closed))",
        "enable",
    )


def boundary_cases():
    arm = "expected = dict(expected, prior_unused_confirmed=True, issued_unused_confirmed=True)"
    return [
        immediate_guard(),
        ("self-edited", "require(sha256(raw).hexdigest() == RECOVERY_APPROVAL)", "require(True)", "identity"),
        ("tamper", 'require(digest.hexdigest() == approval["first_sha256"])', "require(True)", "identity"),
        ("partial", 'coverage="full-token-lifecycle"', 'coverage=history["coverage"]', "identity"),
        ("activation-history", "activations=0,", 'activations=history["activations"],', "identity"),
        ("unknown-use", "uses=0,", 'uses=history["uses"],', "identity"),
        ("renewal-history", "renewals=0,", 'renewals=history["renewals"],', "identity"),
        ("prior-denied", "denials=0,", 'denials=history["denials"],', "identity"),
        ("failures-unknown", "failures=0,", 'failures=history["failures"],', "identity"),
        (
            "different-counts",
            "counts_reconciled=True,",
            'counts_reconciled=history["counts_reconciled"],',
            "identity",
        ),
        (
            "coverage-gap",
            'grant["valid_from"] <= collected <= time.time()',
            "collected <= time.time()",
            "identity",
        ),
        (
            "future-report",
            'grant["valid_from"] <= collected <= time.time()',
            'grant["valid_from"] <= collected',
            "identity",
        ),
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


def check_mutation(case, guard, change, point, crossed):
    with tempfile.TemporaryDirectory() as tmp:
        t = Trial(Path(tmp).resolve(), case)
        assert t.dispatch() == 1 and not crossed(t, point), case
    with tempfile.TemporaryDirectory() as tmp:
        t = Trial(Path(tmp).resolve(), case)
        sources = (t.module, t.lib / "linux_enrollment_session.py")
        (path,) = [x for x in sources if guard in x.read_text()]
        src = path.read_text()
        assert src.count(guard) == 1, case
        path.write_text(src.replace(guard, change))
        t.dispatch()
        assert crossed(t, point), (case, point, t.ops)


def check_delivery(t, fail):
    assert t.ops.count("create") == 1, fail
    if fail in DENY_ENABLE:
        assert "enable" not in t.ops, fail
        if fail in LATE_DAMAGE:
            assert t.marker_damage and "verify" in t.received and not t.service["enabled"], fail
            assert t.ops == ["create", "deliver", "disable"], fail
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


def check_close_retry(t, fail):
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


def check_adoption(t, refused):
    # The production pins are never touched. Only install the synthetic proof
    # in both components of the isolated dispatcher after a complete run.
    original_code = t.module.read_bytes()
    book = t.lib / base["DECL"]
    original_book = book.read_bytes()
    t.earlier[t.uuid] = t.service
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


def check_proof_integrity(t, refused):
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


def check_failed_peer():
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


def check_disable_attribution():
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
