"""Owner-only custody of one existing Cloudflare connector. No secret input or GitHub sink."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import resource
import stat
import subprocess
import termios
import time
from uuid import UUID

RECIPE = "cloudflare-tunnel-vault"
TARGET = "9fb3e55c2e47df5edd705a9ada220e40d475ac52101b43e07d12446ef86bb71d"
SCOPES = {"argotunnel.write", "teams-connector-cloudflared.write", "teams-connectors.write"}
# Fingerprint of the single inactive tunnel's dashboard-checked, non-secret metadata.
# A null config on its own is not evidence that a tunnel is unrouted.
INITIAL_SHA256 = "11513a7c7a3817d536c243bb01623b418c5e59286a8c90071980994c797631cd"
INITIAL_SCOPES = {"user:read", "account:read", "teams-connector-cloudflared.read",
                  "teams-connector-cloudflared.write"}


def require(condition):
    if not condition:
        raise ValueError("unverified")


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def guid(value):
    require(isinstance(value, str) and UUID(value).int and str(UUID(value)) == value)
    return value


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def contract(name, rec):
    require(name == rec["kind"] == RECIPE and rec["destination"] == "bitwarden-only")
    require(rec["values"] == ["existing_connector"] and rec["names"] == ["TUNNEL_CONNECTOR"])
    require(set(rec) == {"kind", "destination", "values", "names", "target_sha256", "evidence"})
    require(rec["target_sha256"] == TARGET and rec["evidence"])


def target(run, argv):
    contract(run.recipe_name, run.recipe)
    fixed = ["--recipe", RECIPE, "TUNNEL_CONNECTOR", run.repo, "--repo-dir", run.repo_dir]
    require(list(argv) == fixed + (["--dry-run"] if run.dry else []))
    require(Path(run.repo_dir).is_absolute())
    path = Path(run.repo_dir) / "tunnel-vault-target.json"
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size < 16384)
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == TARGET)
    t = json.loads(data, object_pairs_hook=unique)
    require(t["repository"] == run.repo and t["profile"] != "default")
    require(len({guid(t[k]) for k in ("tunnel", "organization", "collection")}) == 3)
    require(t["home"] == str(Path.home()) and set(t["cf"] + [t["bw"]]) <= t["pins"].keys())
    for binary, digest in t["pins"].items():
        path = Path(binary)
        info = path.stat()
        require(path.is_absolute() and stat.S_ISREG(info.st_mode) and not info.st_mode & 0o022
                and info.st_uid in (0, os.getuid()) and file_hash(path) == digest)
    return t


def invoke(argv, env, payload=None):
    # Never inherit auth overrides, debug flags, a repository CWD or a terminal on stdout.
    result = subprocess.run(argv, env=env, cwd="/", capture_output=True, timeout=45,
                            input=payload if payload is not None else b"", start_new_session=True)
    require(result.returncode == 0 and not result.stderr)
    return result.stdout


def check_initial(tunnel, config, scopes):
    fields = ("id", "account_tag", "name", "tun_type", "status", "config_src", "remote_config",
              "conns_active_at", "conns_inactive_at", "created_at", "deleted_at", "connections")
    require(set(fields) <= tunnel.keys() and tunnel["remote_config"] is True)
    require(tunnel["conns_active_at"] is None and tunnel["deleted_at"] is None)
    require(set(config) == {"config", "tunnel_id", "version", "source", "created_at"})
    require(config["config"] is None and type(config["version"]) is int and config["version"] == 0)
    require(tunnel["created_at"] == tunnel["conns_inactive_at"] == config["created_at"])
    require(len(scopes) == len(set(scopes)) and set(scopes) - {"offline_access"} == INITIAL_SCOPES)
    metadata = [{key: tunnel[key] for key in fields}, config]
    encoded = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("ascii")
    require(hashlib.sha256(encoded).hexdigest() == INITIAL_SHA256)


class Owner:
    def __init__(self, t):
        self.t = t
        self.initial_config = None
        self.base = {"HOME": t["home"], "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"}
        self.vault = dict(self.base, NODE_OPTIONS="--disable-warning=DEP0040")

    def cf(self, *args):
        # Match the owner's keyring-backed login even when the CLI default is unset.
        env = dict(self.base, CI="1", CLOUDFLARE_TELEMETRY_DISABLED="1",
                   CLOUDFLARE_AUTH_USE_KEYRING="true", CLOUDFLARE_ACCOUNT_ID=self.t["account"])
        argv = [*self.t["cf"], *args, "--profile", self.t["profile"]]
        return json.loads(invoke(argv, env), object_pairs_hook=unique)

    def bw(self, *args, payload=None):
        raw = invoke([self.t["bw"], *args, "--nointeraction"], self.vault, payload)
        return json.loads(raw, object_pairs_hook=unique)

    def account(self, expected):
        user = self.bw("status")
        require(user["status"] == expected and user["userEmail"].casefold() == self.t["user"])
        require(user["serverUrl"] in (None, "https://vault.bitwarden.com", "https://vault.bitwarden.eu"))
        return guid(user["userId"]), user["serverUrl"]

    def cloud(self):
        t = self.t
        who = self.cf("auth", "whoami", "--json")
        require(who["authenticated"] is True and who["tokenValid"] is True)
        p = who["profile"]
        require(p["name"] == t["profile"] and p["source"] == "--profile" and p["overridden"] is False)
        require(who["email"].casefold() == t["user"] and type(who["scopes"]) is list
                and SCOPES.intersection(who["scopes"]))
        require(sum(a["id"] == t["account"] for a in who["accounts"]) == 1)
        tunnel = self.cf("tunnels", "get", t["tunnel"])
        require(tunnel["id"] == t["tunnel"] and tunnel["account_tag"] == t["account"]
                and tunnel["name"] == t["name"] and tunnel["config_src"] == "cloudflare"
                and tunnel["tun_type"] == "cfd_tunnel" and tunnel["status"] == "inactive"
                and tunnel["connections"] == [] and tunnel.get("deleted_at") is None)
        config = self.cf("tunnels", "config", "get", t["tunnel"])
        require(config["tunnel_id"] == t["tunnel"] and config["source"] == "cloudflare")
        require("config" in config)
        initial = config["config"] is None
        require(self.initial_config is None or self.initial_config is initial)
        if initial:
            check_initial(tunnel, config, who["scopes"])
        else:
            require(isinstance(config["config"], dict))
            require(config["config"].get("ingress") in ([], [{"service": "http_status:404"}]))
        self.initial_config = initial

    def unlock(self):
        # Pinned Bitwarden reads the password from the owner's TTY. Only its
        # native prompt uses stderr. The raw session is confined to bw children.
        attrs = termios.tcgetattr(0)
        try:
            result = subprocess.run([self.t["bw"], "unlock", "--raw"], stdout=subprocess.PIPE,
                                    cwd="/", env=self.vault, timeout=120)
            require(result.returncode == 0)
            key = result.stdout.decode("ascii").rstrip("\r\n")
            require(key and key.isprintable() and not any(c.isspace() for c in key))
            self.vault["BW_SESSION"] = key
        finally:
            termios.tcsetattr(0, termios.TCSANOW, attrs)

    def lock(self, owner):
        try:
            invoke([self.t["bw"], "lock", "--nointeraction"], self.vault)
        finally:
            self.vault.pop("BW_SESSION", None)
        require(self.account("locked") == owner)

    def scope(self, owner):
        t = self.t
        require(self.account("unlocked") == owner)
        org, = [o for o in self.bw("list", "organizations", "--search", t["organization_name"])
                if o["name"] == t["organization_name"]]
        require(org["object"] == "organization" and org["id"] == t["organization"]
                and org["status"] == 2 and org["enabled"] is True)
        col, = [c for c in self.bw("list", "collections", "--organizationid", org["id"],
                                   "--search", t["collection_name"]) if c["name"] == t["collection_name"]]
        require(col["object"] == "collection" and col["organizationId"] == org["id"]
                and col["id"] == t["collection"])
        acl = self.bw("get", "org-collection", t["collection"], "--organizationid", org["id"])
        require(acl["object"] == "org-collection" and acl["organizationId"] == org["id"]
                and acl["id"] == t["collection"]
                and acl["name"] == t["collection_name"] and acl["groups"] == [])
        users = acl["users"]
        require(len(users) == t["managers"] and all(
            x["manage"] is True and x["readOnly"] is False and x["hidePasswords"] is False for x in users))
        ids = {guid(x["id"]) for x in users}
        require(len(ids) == t["managers"])
        return ids


def bound_connector(value, t):
    # cloudflared ParseToken / connection.TunnelToken. This binds routing metadata,
    # not a proof that cloudflared connected. The value comes only from the provider.
    require(type(value) is str)
    token = json.loads(base64.b64decode(value, validate=True), object_pairs_hook=unique)
    require(set(token) <= {"a", "s", "t", "e"} and token.get("e", "") == "")
    require(token["a"] == t["account"] and token["t"] == t["tunnel"])
    require(base64.b64decode(token["s"], validate=True))


def verify_item(row, t, value):
    require(row["object"] == "item" and row["type"] == 2 and row["secureNote"]["type"] == 0)
    require(row["name"] == t["name"] and row["organizationId"] == t["organization"]
            and row["collectionIds"] == [t["collection"]] and row.get("deletedDate") is None)
    hidden, public = row["fields"]
    require(hidden["type"] == 1 and hidden["name"] == "Tunnel token"
            and hmac.compare_digest(hidden["value"], value))
    require(public["type"] == 0 and public["name"] == "Tunnel UUID" and public["value"] == t["tunnel"])
    return guid(row["id"])


def marker_path(t):
    # A tool upgrade or a change of destination must not grant a second attempt.
    key = hashlib.sha256((t["account"] + "/" + t["tunnel"]).encode()).hexdigest()
    return Path(t["home"]) / (".tunnel-vault-" + key + ".attempt")


def transfer(run, client, owner, confirm):
    t = client.t
    deadline = time.monotonic() + 900
    before = client.scope(owner)
    require(confirm(t) and time.monotonic() < deadline)
    client.cloud()
    require(client.scope(owner) == before and time.monotonic() < deadline)
    # A persistent empty marker prevents a second attempt after timeout, crash or success.
    with marker_path(t).open("xb"):
        pass
    run.detail = "connector request started, no vault submission"
    value = client.cf("tunnels", "token", "get", t["tunnel"])
    bound_connector(value, t)
    client.cloud()
    require(client.scope(owner) == before and time.monotonic() < deadline)
    body = dict(type=2, secureNote={"type": 0}, name=t["name"], organizationId=t["organization"],
                collectionIds=[t["collection"]],
                fields=[dict(name="Tunnel token", type=1, value=value),
                        dict(name="Tunnel UUID", type=0, value=t["tunnel"])])
    payload = base64.b64encode(json.dumps(body).encode()) + b"\n"
    run.detail = "creation result unknown, do not retry"
    item_id = verify_item(client.bw("create", "item", payload=payload), t, value)
    run.detail = "item created, readback pending, do not retry"
    require(verify_item(client.bw("get", "item", item_id), t, value) == item_id)
    require(client.scope(owner) == before and time.monotonic() < deadline)
    run.detail = "single item verified, do not retry"


def confirm_owner(t):
    print(t["name"], "→", t["organization_name"], "/", t["collection_name"])
    print("Confirm no routes, approved readers, direct edit permission, no duplicate (including trash), "
          "and exclusive custody. Type STORE ONCE to continue.")
    return input() == "STORE ONCE"


def execute(run, argv):
    run.detail = "binding not verified"
    t = target(run, argv)
    if run.dry:
        run.detail = "target and local tools only"
        run.ledger("allow", "tunnel-vault-preflight")
        print("PREFLIGHT ONLY: pinned target and tools match. No login, connector request or vault write.")
        return
    run.detail = "owner preflight, no item submitted"
    require(all(os.isatty(fd) for fd in (0, 1, 2)))
    require(not os.path.lexists(marker_path(t)))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    client = Owner(t)
    client.cloud()
    owner = client.account("locked")
    try:
        client.unlock()
        transfer(run, client, owner, confirm_owner)
    finally:
        try:
            client.lock(owner)
        except BaseException:
            run.detail += "; CLI lock unconfirmed, run bw lock"
            raise
    run.ledger("allow", "tunnel-vault-stored")
    print("Verified one organization, one collection and one item. CLI locked. No connection test.")
