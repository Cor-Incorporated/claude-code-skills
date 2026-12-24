"""Synthetic on-disk records, same file checks, lock, transcript parser and audit reader as the dispatcher."""

import fcntl
import json
import runpy
import tempfile
import time
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

fixture = runpy.run_path(str(Path(__file__).with_name("linux_recovery_fixture.py")))
module = runpy.run_path(str(fixture["base"]["LIB"] / "linux_incident_evidence.py"))
review = module["review"]
api = module["api"]
fp = api["fingerprint"]
write = api["private_json"]


def save(path, obj):
    write(path, obj)
    return sha256(path.read_bytes()).hexdigest()


def prepare(root, count, fail):
    t = fixture["Trial"](root, "not-adopted")
    base = t.base
    directory = root / "incident-review"
    directory.mkdir(mode=0o700)

    def original(name):
        body = name.encode()
        h = sha256(body).hexdigest()
        p = directory / (h + ".source")
        p.write_bytes(body)
        p.chmod(0o600)
        return h

    def mark(name):
        if fail == "audit-missing" and name.startswith("incident-reviewed-"):
            return
        row = dict(
            rule="recipe-" + api["RECIPE"] + "-" + name,
            component="secret-register",
            decision="allow",
            source="real",
        )
        if fail == "fake-ledger":
            row.update(source="test")
        with t.log.open("a") as f:
            print(json.dumps(row), file=f)
            if fail == "duplicate" and "reserved-" in name:
                print(json.dumps(row), file=f)

    order = list(t.t["hosts"])
    now = int(time.time())
    g = {k: t.grant[k] for k in ("first_sha256", "prior_id", "metadata", "target_sha256")}
    roles = {k: fp(k) for k in ("operator", "examiner", "owner", "approver")}
    if fail == "self-review":
        roles["examiner"] = roles["operator"]
    g.update(
        custodian=roles["examiner"],
        retention_until=now + 3600,
        status="effective-once",
        order=order,
        history="unknown",
        cause="unanswered-arm-unresolved",
        roles=roles,
        account=t.t["account"],
        tpm={k: fp(k) for k in order},
        examiner_key_sha256=fp("test-examiner"),
        applications_sha256=fp([fp("app")]),
        records={k: original(k) for k in ("case", "standard", "adoption", "risk")},
        valid_from=now - 190,
        valid_until=now + 2400,
    )
    if fail == "draft":
        g.update(status="draft")
    if fail == "expired":
        g.update(valid_until=now - 1)
    if fail == "future":
        g.update(valid_from=now + 1)
    if fail == "invented":
        g.update(history="unused")
    if fail == "no-retention":
        g.update(retention_until=now)
    if fail == "too-short":
        g.update(valid_until=now + 895)
    if fail == "wrong-tenant":
        g.update(account="other")
    if fail == "missing-source":
        (directory / (g["records"]["risk"] + ".source")).unlink()
    case = save(directory / "decision.json", g)
    first = api["Session"](t.t, order[0])
    api["verify_first"](first, g)
    ids, devices, hashes = [t.previous], [], []
    prev = case
    for i in range(count + 1):
        when = now - 5 - (count - i) * 30
        cloud = dict(
            origin=original("cloud" + str(i)),
            actor=roles["examiner"],
            account=g["account"],
            old=dict(
                id=first.rcpt["id"],
                created=first.rcpt["created"],
                deadline=first.rcpt["deadline"],
                client_hash=first.rcpt["client_hash"],
                last_seen=None,
                permanent_exclusion=True,
                mutations_monitored=True,
                change_owner=g["roles"]["approver"],
            ),
            inventory_complete=True,
            app_total=1,
            apps=[dict(app=fp("app"), matching_rules=[], unresolved_selectors=[], grants=[])],
            disabled_ids=sorted(ids),
            enrollment_policies=[],
            renewable=[],
            sessions=[],
            persistent_connections=[],
            derived_rights=[],
            unresolved=[],
            device_delta=sorted(devices),
        )
        host = dict(
            origin=original("host" + str(i)),
            actor=roles["operator"],
            host=fp(t.t["hosts"][first.node]),
            tpm=g["tpm"][first.node],
            metadata=g["metadata"],
            state="isolated-never-restore" if i else "unknown-private-uninstalled",
            owner=0,
            mode="0600",
            links=1,
            unexpected=[],
        )
        obs = dict(
            previous=prev,
            observed_at=when,
            case=g["records"]["case"],
            current_decision=case,
            revoked=False,
            adverse_events=[],
            history="unknown",
            cloud=cloud,
            host=host,
        )
        if i == count:
            if fail in (
                "renewable",
                "sessions",
                "persistent_connections",
                "derived_rights",
                "enrollment_policies",
                "device_delta",
            ):
                cloud[fail].append(fp("unexpected"))
            if fail == "stale":
                obs["observed_at"] = now - 85
            if fail == "revoked":
                obs["revoked"] = True
            if fail == "evidence-of-use":
                obs["adverse_events"] = ["denied"]
            if fail == "unresolved":
                cloud["apps"][0]["unresolved_selectors"] = ["any"]
            if fail == "history-signal":
                cloud["old"]["last_seen"] = now
            if fail == "not-permanent":
                cloud["old"]["permanent_exclusion"] = False
            if fail == "partial":
                cloud["app_total"] = 2
            if fail == "app-substitution":
                cloud["apps"][0]["app"] = fp("unreviewed")
            if fail == "not-disabled":
                cloud["disabled_ids"].pop()
            if fail == "restored":
                host["state"] = "restored"
            if fail == "skip":
                obs["previous"] = fp("missing")
            if fail == "link":
                host["links"] = 2
            hashes.append(save(directory / f"stage-{i}.json", dict(observation=obs)))
            break
        parent = fp([prev, fp(obs)])
        n = order[i]
        job = api["Witnessed"](t.t, n)
        device = fp(["device", i])
        if i == 1 and fail == "duplicate-device":
            device = devices[0]
        if not i:
            mark("recovery-reserved-" + g["first_sha256"])
            job.base = t.out
            job.base.mkdir(mode=0o700)
            for attr in ("claim", "record", "attempt", "closed"):
                setattr(job, attr, t.out / getattr(job, attr).name)
            job.profile = "enroll6-" + n + "-r1-posture"
            job.binding = dict(
                approval_sha256=case,
                target_sha256=t.pin,
                node=n,
                first_sha256=g["first_sha256"],
                prior_id_sha256=fp(t.previous),
                prior_client_hash=first.rcpt["client_hash"],
            )
            job.grant = g
            custody = api["custody"](job)
            write(t.out / "reserved", job.binding)
            write(t.out / "custody", custody)
            mark("recovery-isolated-" + fp(custody))
        else:
            mark("peer-reserved-" + fp([t.pin, case, n]))
        start = when + 3
        cred = ids[0] if fail == "reused-id" else str(uuid4())
        job.rcpt = dict(id=cred, created=start, deadline=start + 800, client_hash=fp(cred))
        if fail == "issued-before-proof":
            job.rcpt["created"] = start - 5
        if fail == "reused-client":
            job.rcpt["client_hash"] = first.rcpt["client_hash"]
        write(job.claim, dict(node=n, start=start))
        write(job.record, job.rcpt)
        if not i:
            h = sha256(fp(job.binding).encode())
            for p in (job.claim, job.record):
                h.update(sha256(p.read_bytes()).digest())
            mark("recovery-issued-" + h.hexdigest())
            mark("disabled-recovery-" + n + "-recover-" + h.hexdigest())
            if fail == "second-close":
                mark("disabled-recovery-" + n + "-recover-close-" + h.hexdigest())
        write(job.closed, dict(accepted=fail != "rejected", disabled=True, detached=fail != "attached"))
        write(job.attempt, dict(id=cred))
        phases = api["_session"]["expected_phases"](job, parent, device, False)
        if not i:
            before = job.prerequisites()
            del before["new_mdm"]
            before.update(
                operator_ready=True,
                incident=custody,
                uninstalled=True,
                exclusive_custody=True,
                registration_delta=0,
                unexpected=0,
                prior_history="unknown",
                containment=parent,
            )
            phases = {"recovery-before": before, **{k: v for k, v in phases.items() if k != "before"}}
            phases["profile"].update(unlinked_policy_ready=True)
            phases["arm"].update(prior_history="unknown", containment=parent)
            if fail == "invented-arm":
                phases["arm"]["prior_unused_confirmed"] = True
        if fail == "non-tpm":
            phases["registration"]["hardware_bound"] = False
        if fail == "wrong-id":
            phases["after"]["cloud_device_sha256"] = fp("someone-else")
        for j, (step, facts) in enumerate(phases.items()):
            nonce = uuid4().hex
            p = job.base / (n + "." + nonce + ".request")
            request = dict(
                step=step, challenge=nonce, node=n, account=g["account"], service_token_id=cred if j else None
            )
            write(p, request)
            write(p.with_suffix(".observed"), dict(request, observed_at=start + 2 * j - 1, facts=facts))
        paths = job.base.glob(n + ".*") if i else job.base.iterdir()
        proof = fp(
            dict(
                previous=parent,
                target=t.pin,
                node=n,
                files={p.name: sha256(p.read_bytes()).hexdigest() for p in paths},
            )
        )
        mark("enrollment-proof-" + proof)
        acceptance = dict(
            observed_at=start + 11,
            proof=proof,
            reviewer=roles["examiner"],
            node=n,
            host=fp(t.t["hosts"][n]),
            tpm=g["tpm"][n],
            registration=device,
            hardware_bound=True,
            disabled_id=cred,
            client_hash=fp(cred),
            policy_ids=[],
            unexpected=[],
            route_changes=[],
            legacy_verified=True,
            unapproved_access=False,
            independent_readback=original("witness" + str(i)),
        )
        if fail == "route":
            acceptance["route_changes"] = ["unexpected"]
        if fail == "tpm-swap":
            acceptance["tpm"] = fp("other-tpm")
        if fail == "old-down":
            acceptance["legacy_verified"] = False
        preopen = dict(
            obs,
            previous=parent,
            observed_at=start + 1,
            cloud=dict(cloud, disabled_ids=sorted(ids + [cred]), origin=original("pre-cloud" + str(i))),
            host=dict(host, origin=original("pre-host" + str(i)), state="isolated-never-restore"),
        )
        if fail == "recheck-missing":
            preopen["cloud"]["sessions"] = None
        if fail == "already-open":
            preopen["cloud"]["enrollment_policies"] = [cred]
        if fail == "same-origin":
            preopen["cloud"]["origin"] = cloud["origin"]
        if fail == "too-late":
            preopen["observed_at"] = start + 9
        pin = save(
            directory / f"stage-{i}.json", dict(observation=obs, preopen=preopen, acceptance=acceptance)
        )
        hashes.append(pin)
        prev = fp([proof, pin])
        ids.append(cred)
        devices.append(device)
    snapshot = directory / "snapshot.json"
    seal = save(snapshot, dict(decision=case, accepted_prefix=count, evidence=hashes))
    mark("incident-reviewed-" + fp([case, seal]))
    if fail == "extra-attempt":
        write(base / "node4.claim", {})
    if fail == "history-tamper":
        first.claim.write_bytes(first.claim.read_bytes() + b" ")
    if fail == "stage-tamper":
        (directory / "stage-0.json").write_text("{}")
    if fail == "bad-mode":
        snapshot.chmod(0o644)
    if fail == "wrong-pin":
        case = fp("different")
    if fail == "late-activation":
        write(first.attempt, {})
    return t, case


def exercise(count, fail=""):
    with tempfile.TemporaryDirectory() as d:
        root = Path(d).resolve()
        t, case = prepare(root, count, fail)
        before = fixture["snapshot"](t.base)

        def between(*args):
            result = module["verify_chain"](*args)
            if fail == "mid-read-change":
                (root / "incident-review" / "stage-0.json").write_text("{}")
            if fail == "ledger-lost":
                t.log.unlink()
            return result

        with (root / "enrollment6-review-target.json").open("rb") as lock:
            if fail == "locked":
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with (
                patch.object(Path, "cwd", return_value=root),
                patch.object(Path, "home", return_value=root),
                patch.dict(api, TARGET=t.pin),
                patch.dict(api["successful"].__globals__, TARGET=t.pin),
                patch.dict(review.__globals__, DECISION_SHA256=None if fail == "default" else case),
                patch.dict(review.__globals__, verify_chain=between),
            ):
                try:
                    value = review()
                except (ValueError, BlockingIOError, FileNotFoundError):
                    if not fail:
                        raise
                else:
                    assert not fail and value == count, fail
        assert fixture["snapshot"](t.base) == before and not t.ops and not t.received
        if not fail and not count:
            assert t.dispatch() == 1 and not t.ops and not t.received


if __name__ == "__main__":
    for count in (0, 1, 5):
        exercise(count)
    groups = [
        "default history-signal not-permanent no-retention too-short wrong-pin draft expired future invented "
        "wrong-tenant self-review missing-source revoked evidence-of-use unresolved partial stale locked "
        "fake-ledger audit-missing extra-attempt history-tamper late-activation bad-mode stage-tamper "
        "app-substitution mid-read-change ledger-lost",
        "recheck-missing already-open same-origin too-late renewable sessions persistent_connections "
        "derived_rights enrollment_policies device_delta not-disabled restored skip link reused-id "
        "reused-client second-close rejected attached invented-arm non-tpm wrong-id route tpm-swap "
        "old-down duplicate issued-before-proof",
        "duplicate-device",
    ]
    for count, group in enumerate(groups):
        for name in group.split():
            exercise(count, name)
    print(
        "PASS offline incident replay prefixes=0,1,5 denials=%d initial-records=preserved dispatcher=closed"
        % sum(len(g.split()) for g in groups)
    )
