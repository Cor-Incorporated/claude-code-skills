"""Read-only review of one incident. No enrollment, close, release or audit writes."""

import fcntl
import os
import runpy
import stat
import time
from hashlib import sha256
from pathlib import Path

# Independent adoption and snapshot review are distinct. Neither is an input option.


source = Path(__file__).resolve().with_name("linux_enrollment.py")
info = source.lstat()
if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
    raise ValueError("unsafe source")
api = globals().get("dispatcher") or runpy.run_path(str(source))
DECISION_SHA256 = api["INCIDENT_DECISION"]
# A 15 minute credential, plus a separate closing and audit reserve.
# Neither window grants an extension to an expiring approval or credential.
CLOSE_RESERVE = 900
ISSUE_WINDOW = 900 + CLOSE_RESERVE
session = api["_session"]
require, same, read, parse = (api[k] for k in ("require", "same", "read_file", "parse"))
digest, fingerprint = api["digest_text"], api["fingerprint"]


def pinned(path, expected):
    raw = read(path)
    require(sha256(raw).hexdigest() == digest(expected))
    return parse(raw)


def original(folder, ref):
    # Non-sensitive, reviewed evidence extracts only. Never open automation inputs.
    path = folder / (digest(ref) + ".source")
    raw = read(path)
    require(raw.strip() and sha256(raw).hexdigest() == ref)


def decision(target, folder):
    g = pinned(folder / "decision.json", DECISION_SHA256)
    order = g["order"]
    require(type(order) is list and len(order) == len(target["hosts"]) == 5)
    require(set(order) == set(target["hosts"]) and all(n.isascii() and n.isalnum() for n in order))
    require(type(g["valid_from"]) is type(g["valid_until"]) is int)
    require(g["valid_from"] <= time.time() < g["valid_until"])
    roles = {k: digest(g["roles"][k]) for k in ("owner", "approver", "operator", "examiner")}
    require(roles["owner"] != roles["approver"] and roles["operator"] != roles["examiner"])
    refs = {k: digest(g["records"][k]) for k in ("case", "standard", "adoption", "risk")}
    require(len(set(refs.values())) == len(refs))
    for ref in refs.values():
        original(folder, ref)
    require(type(g["retention_until"]) is int and g["retention_until"] > g["valid_until"])
    same(
        g,
        dict(
            retention_until=g["retention_until"],
            custodian=roles["examiner"],
            examiner_key_sha256=digest(g["examiner_key_sha256"]),
            status="effective-once",
            history="unknown",
            cause="unanswered-arm-unresolved",
            order=order,
            roles=roles,
            records=refs,
            account=target["account"],
            target_sha256=api["TARGET"],
            applications_sha256=digest(g["applications_sha256"]),
            prior_id=api["uid"](g["prior_id"]),
            first_sha256=digest(g["first_sha256"]),
            metadata=digest(g["metadata"]),
            valid_from=g["valid_from"],
            valid_until=g["valid_until"],
            tpm={n: digest(g["tpm"][n]) for n in order},
        ),
    )
    require(len(set(g["tpm"].values())) == 5)
    first = api["Session"](target, order[0])
    api["private_dir"](first.base)
    api["verify_first"](first, g)
    require(first.rcpt["deadline"] <= g["valid_from"])
    return first, g


def containment(row, first, g, previous, ids, devices, isolated):
    # Two independent projections, sealed together by the snapshot reviewer.
    cloud, host = row["cloud"], row["host"]
    apps = cloud["apps"]
    require(type(apps) is list and len(apps) > 0)
    require(len({digest(a["app"]) for a in apps}) == len(apps))
    require(fingerprint(sorted(a["app"] for a in apps)) == g["applications_sha256"])
    for a in apps:
        same(a, dict(app=a["app"], matching_rules=[], unresolved_selectors=[], grants=[]))
    when = row["observed_at"]
    require(type(when) in (int, float) and g["valid_from"] <= when < g["valid_until"])
    require(digest(cloud["origin"]) != digest(host["origin"]))
    require(cloud["old"]["last_seen"] is None)
    same(
        row,
        dict(
            previous=previous,
            observed_at=when,
            case=g["records"]["case"],
            current_decision=DECISION_SHA256,
            revoked=False,
            adverse_events=[],
            history="unknown",
            cloud=dict(
                origin=cloud["origin"],
                actor=g["roles"]["examiner"],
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
                app_total=len(apps),
                apps=apps,
                disabled_ids=sorted(ids),
                enrollment_policies=[],
                renewable=[],
                sessions=[],
                persistent_connections=[],
                derived_rights=[],
                unresolved=[],
                device_delta=sorted(devices),
            ),
            host=dict(
                origin=host["origin"],
                actor=g["roles"]["operator"],
                host=fingerprint(first.t["hosts"][first.node]),
                tpm=g["tpm"][first.node],
                state="isolated-never-restore" if isolated else "unknown-private-uninstalled",
                metadata=g["metadata"],
                owner=0,
                mode="0600",
                links=1,
                unexpected=[],
            ),
        ),
    )
    return when


def replay(first, g, node, previous, home, *, publishing=False):
    # Replay the same issued/claim/closed files and phase challenges as the dispatcher.
    # The incident has its own evidence contract; never modify the verified-nonuse contract.
    incident = node == first.node
    job = api["Witnessed"](first.t, node)
    if incident:
        job.base = first.base / ("recovery-" + node)
        api["private_dir"](job.base)
        for attr in ("claim", "record", "closed", "attempt"):
            setattr(job, attr, job.base / getattr(job, attr).name)
        job.name = "enroll6-" + node + "-r1-only"
        job.profile = "enroll6-" + node + "-r1-posture"
        job.grant = g
        job.binding = dict(
            approval_sha256=DECISION_SHA256,
            target_sha256=api["TARGET"],
            node=node,
            first_sha256=g["first_sha256"],
            prior_id_sha256=fingerprint(g["prior_id"]),
            prior_client_hash=first.rcpt["client_hash"],
        )
    paths = job.base.iterdir() if incident else job.base.glob(node + ".*")
    files = {p: read(p) for p in paths}
    start = api["issue_receipt"](job)
    same(parse(files[job.closed]), dict(accepted=True, disabled=True, detached=True))
    same(parse(files[job.attempt]), dict(id=job.rcpt["id"]))
    phases = session["read_phases"](job, files, incident)
    device = digest(phases["registration"]["facts"]["host_device_sha256"])
    expected = session["expected_phases"](job, previous, device, False)
    if incident:
        custody = api["custody"](job)
        same(parse(files[job.base / "reserved"]), job.binding)
        same(parse(files[job.base / "custody"]), custody)
        api["RecoveryRecord"].bind_issue(job)
        for marker in (
            "recovery-isolated-" + fingerprint(custody),
            job.issued_marker,
            api["final_rule"](job, "recover"),
        ):
            api["audit_count"](home, marker, 1)
        api["audit_count"](home, api["final_rule"](job, "recover-close"), 0)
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
            containment=previous,
        )
        expected = {"recovery-before": before, **{k: v for k, v in expected.items() if k != "before"}}
        expected["profile"].update(unlinked_policy_ready=True)
        expected["arm"].update(prior_history="unknown", containment=previous)
    session["check_phases"](job, phases, expected, start)
    at = {k: p["observed_at"] for k, p in phases.items()}
    require(start <= at["profile"] <= at["arm"] < job.rcpt["deadline"] <= g["valid_until"])
    require(start + ISSUE_WINDOW <= g["valid_until"] and at["arm"] - at["profile"] < 60)
    require(job.rcpt["deadline"] + CLOSE_RESERVE <= g["valid_until"])
    require(job.rcpt["created"] <= at["profile"] and at["after"] < g["valid_until"])
    require(0 <= start - at[next(iter(expected))] < 60 and job.rcpt["deadline"] - at["arm"] > 90)
    proof = fingerprint(
        dict(
            previous=previous,
            target=api["TARGET"],
            node=node,
            files={p.name: sha256(data).hexdigest() for p, data in files.items()},
        )
    )
    if not incident:
        same(api["successful"](job, previous), (proof, device))
    api["audit_count"](home, "enrollment-proof-" + proof, int(not publishing))
    require(all(read(p) == data for p, data in files.items()))
    return proof, device, job, at[next(iter(expected))], at["after"], at["profile"], at["arm"]


def verify_chain(target, folder, *, pending=False, active=None, context=None):
    first, g = decision(target, folder)
    home = Path.home() / ".claude"
    raw = read(folder / "snapshot.json")
    api["audit_count"](
        home, "incident-reviewed-" + fingerprint([DECISION_SHA256, sha256(raw).hexdigest()]), int(not pending)
    )
    snap = parse(raw)
    count = snap["accepted_prefix"]
    require(type(count) is int and 0 <= count <= 5)
    same(
        snap,
        dict(decision=DECISION_SHA256, accepted_prefix=count, evidence=[digest(p) for p in snap["evidence"]]),
    )
    require(len(snap["evidence"]) == count + 1)
    if active is not None:
        require(count < 5 and active == g["order"][count] and not pending)
    reserved = count + int(active is not None)
    expected_dirs = [first.base / ("recovery-" + first.node)] if reserved else []
    require(list(first.base.glob("recovery-*")) == expected_dirs)
    ids, clients, devices = {g["prior_id"]}, {first.rcpt["client_hash"]}, set()
    prior = []
    previous = DECISION_SHA256
    ended = g["valid_from"]
    origins = set(g["records"].values())
    for i, n in enumerate(g["order"]):
        marker = (
            "peer-reserved-" + fingerprint([api["TARGET"], DECISION_SHA256, n])
            if i
            else "recovery-reserved-" + g["first_sha256"]
        )
        api["audit_count"](home, marker, int(i < reserved))
        if i and i >= reserved:
            require(not list(first.base.glob(n + ".*")))
    for i, pin in enumerate(snap["evidence"]):
        row = pinned(folder / f"stage-{i}.json", pin)
        when = containment(row["observation"], first, g, previous, ids, devices, i > 0)
        require(ended <= when <= time.time())
        for source_name in ("cloud", "host"):
            origin = row["observation"][source_name]["origin"]
            require(origin not in origins)
            original(folder, origin)
            origins.add(origin)
        if i == count:
            same(row, dict(observation=row["observation"]))
            if active is None:
                if i < 5:
                    require(time.time() + ISSUE_WINDOW <= g["valid_until"])
                require(0 <= time.time() - when < 60)
            if context is not None:
                context.update(
                    first=first,
                    grant=g,
                    ids=ids,
                    devices=devices,
                    clients=clients,
                    parent=fingerprint([previous, fingerprint(row["observation"])]),
                    when=when,
                    origins=origins,
                    prior=prior,
                    snapshot=sha256(raw).hexdigest(),
                    count=count,
                )
            break
        node = g["order"][i]
        parent = fingerprint([previous, fingerprint(row["observation"])])
        proof, device, job, before, after, profile, arm = replay(first, g, node, parent, home)
        require(when <= before < when + 60 and before <= job.rcpt["created"] <= after)
        require(
            job.rcpt["id"] not in ids and job.rcpt["client_hash"] not in clients and device not in devices
        )
        # Recheck exclusion after isolation and immediately before opening the one permitted policy.
        recheck = row["preopen"]
        checked = containment(recheck, first, g, parent, ids | {job.rcpt["id"]}, devices, True)
        require(job.rcpt["created"] <= profile <= checked <= arm < checked + 60)
        for side in ("cloud", "host"):
            ref = recheck[side]["origin"]
            require(ref not in origins)
            original(folder, ref)
            origins.add(ref)
        seen = row["acceptance"]
        require(type(seen["observed_at"]) in (int, float) and after <= seen["observed_at"] <= time.time())
        require(seen["observed_at"] - after < 60)
        same(
            row,
            dict(
                observation=row["observation"],
                preopen=recheck,
                acceptance=dict(
                    observed_at=seen["observed_at"],
                    proof=proof,
                    reviewer=g["roles"]["examiner"],
                    node=node,
                    host=fingerprint(target["hosts"][node]),
                    tpm=g["tpm"][node],
                    registration=device,
                    hardware_bound=True,
                    disabled_id=job.rcpt["id"],
                    client_hash=job.rcpt["client_hash"],
                    policy_ids=[],
                    unexpected=[],
                    route_changes=[],
                    legacy_verified=True,
                    unapproved_access=False,
                    independent_readback=digest(seen["independent_readback"]),
                ),
            ),
        )
        require(seen["independent_readback"] not in origins)
        original(folder, seen["independent_readback"])
        origins.add(seen["independent_readback"])
        prior.append(job)
        ids.add(job.rcpt["id"])
        clients.add(job.rcpt["client_hash"])
        devices.add(device)
        ended = seen["observed_at"]
        previous = fingerprint([proof, pin])
    require(
        set(folder.iterdir())
        == {
            folder / s
            for s in [
                "snapshot.json",
                "decision.json",
                *[f"stage-{i}.json" for i in range(count + 1)],
                *[o + ".source" for o in origins],
            ]
        }
    )
    api["verify_first"](first, g)
    return count


def review():
    """Only a review result, never an operational capability. All exceptions deny."""
    digest(DECISION_SHA256)
    require(api["RECOVERY_APPROVAL"] is None and api["RECOVERY_ACCEPTANCE"] is None)
    require(not os.environ.get("AIDD_LEDGER_PATH") and os.environ.get("AIDD_LEDGER_SOURCE", "real") == "real")
    root = Path.cwd()
    path = root / "enrollment6-review-target.json"
    folder = root / "incident-review"
    api["private_dir"](folder)
    api["private_dir"](root / "issuer-run")
    read(path)
    with path.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        target = pinned(path, api["TARGET"])
        require(target["directory"] == str(root) and target["home"] == str(Path.home()))
        require(target["version"] == 2 and target["profile"] != "default")
        require(len(target["pins"]) == 7 and all(k in target["pins"] for k in target["cli"]))
        api["verify_cli"](target)
        snapshot = read(folder / "snapshot.json")
        count = verify_chain(target, folder)
        require(os.path.samestat(path.lstat(), os.fstat(lock.fileno())))
        same(pinned(path, api["TARGET"]), target)
        require(count == verify_chain(target, folder))
        api["verify_cli"](target)
        api["private_dir"](folder)
        same(pinned(path, api["TARGET"]), target)
        require(
            snapshot == read(folder / "snapshot.json")
            and os.path.samestat(path.lstat(), os.fstat(lock.fileno()))
        )
        return count


if __name__ == "__main__":
    try:
        number = review()
    except Exception:
        raise SystemExit("DENY incident evidence unavailable or inconsistent")
    print("REVIEW ONLY history=unknown accepted_prefix=%d execution=disabled" % number)
