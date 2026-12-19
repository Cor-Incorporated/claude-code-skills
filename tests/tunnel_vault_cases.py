"""Use only fake providers, including for the interactive wrapper exercise."""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import py_compile
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "scripts/lib"
sys.path.insert(0, str(LIB))
import tunnel_vault as v

assert __debug__
tid, org, col, user, other, item = [str(UUID(int=i)) for i in range(1, 7)]
account = "a" * 32
name = "fixture-only"
session = "ephemeral-fake-session"
target = dict(account=account, tunnel=tid, name=name, user="owner@example.invalid",
              organization=org, organization_name="Example", collection=col, collection_name="Test",
              repository="example/unit", profile="test", managers=2, cf=["/fixture/cf"], bw="/fixture/bw")


def encode(**changes):
    obj = dict(a=account, t=tid, s=base64.b64encode(b"fixture").decode())
    obj.update(changes)
    return base64.b64encode(json.dumps(obj).encode()).decode()


def exercise(home, fault, initial=False):
    t = dict(target, home=str(home))
    events, observed = [], {}
    marker = v.marker_path(t)
    run = SimpleNamespace(detail="", dry=False, ledger=lambda *args: events.append(args))
    stamp = "2026-01-02T12:34:56.000010Z"
    unused = dict(id=tid, account_tag=account, name=name, config_src="cloudflare",
                  tun_type="cfd_tunnel", status="inactive", connections=[], deleted_at=None,
                  remote_config=True, conns_active_at=None, conns_inactive_at=stamp, created_at=stamp)
    empty = dict(tunnel_id=tid, source="cloudflare", version=0, config=None, created_at=stamp)
    fixture_hash = hashlib.sha256(json.dumps([unused, empty], sort_keys=True,
                                             separators=(",", ":")).encode()).hexdigest()

    def call(argv, **opts):
        args = argv[1:]
        env = opts["env"]
        assert encode() not in repr(argv) + repr(env) and session not in repr(argv)
        assert opts["cwd"] == "/" and env["HOME"] == t["home"]
        assert not {"CLOUDFLARE_API_TOKEN", "NODE_PATH", "DEBUG"}.intersection(env)
        if argv[0] == t["cf"][0]:
            assert env.get("CLOUDFLARE_AUTH_USE_KEYRING") == "true", "company cf must require the OS keyring"
        else:
            assert "CLOUDFLARE_AUTH_USE_KEYRING" not in env
        if args == ["unlock", "--raw"]:
            assert opts["stdout"] == subprocess.PIPE and "BW_SESSION" not in env
            events.append("unlock")
            if fault == "interrupt":
                raise KeyboardInterrupt
            return subprocess.CompletedProcess(argv, 0, session.encode())
        assert opts["capture_output"] and opts["start_new_session"]
        if argv[0] == t["cf"][0]:
            assert "BW_SESSION" not in env and env["CLOUDFLARE_ACCOUNT_ID"] == account
            assert args[-2:] == ["--profile", "test"]
            args = args[:-2]
            if args == ["auth", "whoami", "--json"]:
                if fault == "no_keyring":
                    events.append("keyring-unavailable")
                    return subprocess.CompletedProcess(argv, 1, b"", b"keyring unavailable")
                row = dict(authenticated=fault != "signed_out", tokenValid=True, email=t["user"],
                           profile=dict(name="test", source="--profile", overridden=fault == "override"),
                           accounts=[dict(id=account)], scopes=[] if fault == "read_only" else ["argotunnel.write"])
                if initial:
                    row["scopes"] = ["user:read", "account:read", "teams-connector-cloudflared.read",
                                     "teams-connector-cloudflared.write", "offline_access"]
                    if fault == "extra_scope":
                        row["scopes"].append("other.write")
            elif args == ["tunnels", "get", tid]:
                row = dict(id=tid, account_tag=account, name=name, config_src="cloudflare",
                           tun_type="cfd_tunnel", status="inactive", connections=[{}] if fault == "active" else [])
                if initial:
                    row = dict(unused)
                    if fault == "was_active":
                        row["conns_active_at"] = stamp
                    if fault == "local":
                        row["remote_config"] = False
                    if fault == "wrong_tunnel":
                        row["id"] = other
            elif args == ["tunnels", "config", "get", tid]:
                row = dict(tunnel_id=tid, source="cloudflare",
                           config=dict(ingress=[{"service": "other"}] if fault == "routed" else []))
                if initial:
                    row = dict(empty)
                    if fault == "missing":
                        del row["config"]
                    elif fault in ("later", "boolean", "string", "float"):
                        row["version"] = {"later":1, "boolean":False, "string":"0", "float":0.0}[fault]
                    elif fault == "other_time":
                        row["created_at"] = "2026-02-02T12:34:56.000010Z"
                    elif fault == "unexpected":
                        row["extra"] = True
                    elif fault == "other_config":
                        row["tunnel_id"] = other
                    elif fault == "routed":
                        row["config"] = {"ingress":[{"service":"other"}]}
                    elif ((fault == "before_fetch" and "unlock" in events) or
                          (fault == "before_store" and "fetch" in events)):
                        row["config"] = {"ingress":[]}
            else:
                assert args == ["tunnels", "token", "get", tid]
                events.append("fetch")
                if fault == "provider_error":
                    return subprocess.CompletedProcess(argv, 1, b"", encode().encode())
                row = {"bad_tunnel": encode(t=other), "bad_account": encode(a="b"*32),
                       "endpoint": encode(e="elsewhere"), "malformed": "invalid"}.get(fault, encode())
        else:
            assert argv[0] == t["bw"] and args[-1] == "--nointeraction"
            args = args[:-1]
            if args == ["status"]:
                row = dict(userEmail=t["user"], userId=user, serverUrl=None,
                           status="unlocked" if "BW_SESSION" in env else "locked")
            elif args == ["lock"]:
                events.append("lock")
                return subprocess.CompletedProcess(argv, int(fault == "lock"), b"", b"")
            elif args == ["list", "organizations", "--search", "Example"]:
                row = [dict(object="organization", name="Example", status=2, id=org, enabled=True)]
            elif args == ["list", "collections", "--organizationid", org, "--search", "Test"]:
                row = [dict(object="collection", name="Test", organizationId=org,
                            id=other if fault == "wrong_collection" else col)]
                if fault == "ambiguous":
                    row.append(dict(row[0], id=other))
            elif args == ["get", "org-collection", col, "--organizationid", org]:
                assert env["BW_SESSION"] == session
                second = item if fault == "drift" and "fetch" in events else other
                row = dict(object="org-collection", organizationId=org, id=col, name="Test",
                           groups=[{}] if fault == "group" else [],
                           users=[dict(id=u, manage=True, readOnly=False, hidePasswords=False)
                                  for u in (user, second)])
            elif args == ["create", "item"]:
                assert fault != "bad_tunnel", "wrong tunnel reached create"
                events.append("create")
                if fault == "timeout":
                    raise TimeoutError(encode())
                obj = json.loads(base64.b64decode(opts["input"]))
                assert obj["fields"][0]["value"] == encode() and obj["collectionIds"] == [col]
                observed.update(obj, id=item, object="item")
                row = dict(observed)
                if fault == "personal":
                    row["organizationId"] = None
            else:
                assert args == ["get", "item", item]
                events.append("readback")
                row = dict(observed)
                if fault == "extra":
                    row["collectionIds"] = [col, other]
                if fault == "wrong_value":
                    row["fields"][0]["value"] = "changed"
        return subprocess.CompletedProcess(argv, 0, json.dumps(row).encode(), b"")

    output = io.StringIO()
    ticks = iter([1, 901] if fault == "expired" else [1, 2, 3, 4, 5])
    with (patch.object(v, "target", return_value=t), patch.object(v.resource, "setrlimit"),
          patch.object(v, "INITIAL_SHA256", "0"*64 if fault == "wrong_pin" else fixture_hash),
          patch.object(v.time, "monotonic", side_effect=ticks),
          patch.object(os, "isatty", return_value=fault != "pipe"),
          patch.object(v.termios, "tcgetattr"), patch.object(v.termios, "tcsetattr"),
          patch.object(v.subprocess, "run", call), patch("builtins.input", return_value=
              "NO" if fault == "cancel" else "STORE ONCE"),
          contextlib.redirect_stdout(output), contextlib.redirect_stderr(output)):
        try:
            v.execute(run, [])
        except (ValueError, TimeoutError, KeyboardInterrupt):
            assert fault
        else:
            assert fault is None, "unexpected success " + str(fault)
        if marker.exists():
            assert marker.read_bytes() == b""
            assert v.marker_path(dict(t, collection=other, profile="changed")) == marker
            try:
                v.execute(run, [])
            except ValueError:
                pass
            else:
                raise AssertionError("retry")
            marker.unlink()
    assert session not in output.getvalue() and encode() not in output.getvalue()
    assert events.count("unlock") == events.count("lock") <= 1
    assert events.count("fetch") <= 1 and events.count("create") <= 1
    if not fault:
        assert events == ["unlock", "fetch", "create", "readback", "lock", ("allow", "tunnel-vault-stored")]
    elif initial:
        expected = {"before_fetch":["unlock","lock"], "before_store":["unlock","fetch","lock"]}
        assert events == expected.get(fault, []), (fault, events)
    elif fault == "no_keyring":
        assert events == ["keyring-unavailable"]
    elif fault not in ("timeout", "personal", "extra", "lock", "wrong_value"):
        assert "create" not in events
    if fault in ("pipe", "signed_out", "override", "read_only", "active", "routed", "group", "interrupt",
                 "cancel", "expired", "ambiguous", "wrong_collection"):
        assert "fetch" not in events


def wrapper(home):
    # Exercise the real shell entry in an isolated copy. Only the fixture binding is substituted.
    for rel in ("scripts/register-secret-verified.sh", "scripts/lib/secret_recipes.py",
                "scripts/lib/slack_oauth_code.py", "scripts/lib/tunnel_vault.py",
                "scripts/lib/secret-verify-recipes.json", "hooks/lib/aidd-ledger.sh"):
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, home / rel)
    tool = home / "must-not-run"
    tool.write_text("#!/bin/sh\nexit 99\n")
    tool.chmod(0o700)
    config = dict(target, home=str(home), bw=str(tool), cf=[str(tool)], pins={str(tool): v.file_hash(tool)})
    manifest = home / "tunnel-vault-target.json"
    manifest.write_text(json.dumps(config))
    manifest.chmod(0o600)
    digest = v.file_hash(manifest)
    decl = home / "scripts/lib/secret-verify-recipes.json"
    impl = home / "scripts/lib/tunnel_vault.py"
    for f in [decl, impl]:
        f.write_text(f.read_text().replace(v.TARGET, digest))
    ledger = home / "ledger"
    env = dict(HOME=str(home), PATH=os.environ["PATH"], AIDD_LEDGER_SOURCE="test", AIDD_LEDGER_PATH=str(ledger))
    argv = ["bash", str(home / "scripts/register-secret-verified.sh"), "--recipe", v.RECIPE,
            "TUNNEL_CONNECTOR", target["repository"], "--repo-dir", str(home)]

    def attempt(cmd, ok=False, case="wrapper"):
        p = subprocess.run(cmd, env=env, capture_output=True, input=b"", timeout=20)
        expected = 0 if ok else 1
        assert p.returncode == expected, f"{case}: expected exit {expected}, got {p.returncode}"
        assert (b"PREFLIGHT ONLY" in p.stdout) == ok
        assert json.loads(ledger.read_text().splitlines()[-1])["decision"] == ("allow" if ok else "deny")
        assert not list(home.glob(".tunnel-vault-*.attempt"))

    attempt(argv + ["--dry-run"], True)
    tool.chmod(0o722)
    attempt(argv + ["--dry-run"])
    tool.chmod(0o700)
    manifest.chmod(0o644)
    attempt(argv + ["--dry-run"])
    manifest.chmod(0o600)
    attempt(argv)  # no terminal
    attempt(argv + ["--env", "other", "--dry-run"])
    attempt(argv + ["--param", "extra=1", "--dry-run"])
    attempt(argv + ["--dry-run", "--dry-run"])
    attempt([x if x != target["repository"] else "other/repo" for x in argv] + ["--dry-run"])
    # Reproduce a same-size edit within the .pyc timestamp resolution, even on slow machines.
    stamp = int(impl.stat().st_mtime)
    py_compile.compile(str(impl), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
    for f in [decl, impl]:
        original = f.read_text()
        f.write_text(original.replace(digest, "a" * 64))
        os.utime(f, (stamp, stamp))
        attempt(argv + ["--dry-run"], case=f.name)
        f.write_text(original)
    print("PASS pin mutations: declaration and same-size source edit with stale bytecode both exit 1")
    manifest.write_text(json.dumps(dict(config, collection=other)))
    attempt(argv + ["--dry-run"])
    print("PASS shell entry: dry run only, wrong repository, overrides and one-sided pin changes rejected")


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    exercise(folder, None, initial=True)
    for fault in ("missing later boolean string float was_active local wrong_tunnel unexpected wrong_pin "
                  "other_time other_config extra_scope routed before_fetch before_store").split():
        exercise(folder, fault, initial=True)
    print("PASS pinned initial config: exact never-connected snapshot only, 16 refusals including drift")
    wrapper(folder)
    with patch.dict(os.environ, CLOUDFLARE_AUTH_USE_KEYRING="false"):
        exercise(folder, None)
    for failure in ("pipe signed_out no_keyring override read_only active routed group interrupt cancel provider_error "
                    "expired ambiguous wrong_collection "
                    "bad_tunnel bad_account endpoint malformed drift timeout personal extra wrong_value lock").split():
        exercise(folder, failure)
    print("PASS cf only: OS keyring selected, unavailable stops before unlock, fetch or create")
    print("PASS simulated providers: one scoped create, independent readback, lock, no retry or plaintext output")
