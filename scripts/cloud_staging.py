"""Run a disposable, loopback-only OIDC and TLS integration check."""
import argparse
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import ipaddress
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.parse import urljoin, urlsplit

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / ".local-staging"


def certificates(directory: Path):
    now = datetime.now(timezone.utc)
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MyHelper staging CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
          .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .sign(ca_key, hashes.SHA256()))
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                            x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    (directory / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (directory / "server.pem").write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    (directory / "server-key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


class FormParser(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.forms, self.current = [], None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.current = {"action": attrs.get("action", ""), "fields": {}}
            self.forms.append(self.current)
        elif tag == "input" and self.current and attrs.get("name"):
            self.current["fields"][attrs["name"]] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None


def origin(url):
    parsed = urlsplit(str(url))
    return parsed.scheme + "://" + parsed.netloc


def wait_ready(client, url, process, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("A staging process exited during startup")
        try:
            if client.get(url).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError("Staging service startup timed out")


def follow(client, response, allowed):
    for _ in range(15):
        if response.status_code not in (301, 302, 303, 307, 308):
            response.raise_for_status()
            return response
        target = urljoin(str(response.request.url), response.headers["location"])
        if origin(target) not in allowed:
            raise RuntimeError("Unexpected redirect origin")
        response = client.get(target)
    raise RuntimeError("Too many redirects")


def sign_in(client, cloud, issuer, username, password):
    allowed = {cloud, issuer}
    response = follow(client, client.get(cloud + "/login"), allowed)
    for _ in range(3):
        if origin(response.request.url) == cloud:
            break
        forms = FormParser(response.text).forms
        if len(forms) != 1:
            raise RuntimeError("Unexpected identity interaction")
        form = forms[0]
        action = urljoin(str(response.request.url), form["action"])
        if origin(action) != issuer:
            raise RuntimeError("Unexpected identity form destination")
        fields = form["fields"]
        if "password" in fields:
            fields.update(username=username, password=password)
        response = follow(client, client.post(action, data=fields, headers={"Origin": issuer}), allowed)
    if origin(response.request.url) != cloud or "Pair a device" not in response.text:
        raise RuntimeError("OIDC sign-in did not complete")


def form_fields(client, url, action):
    response = client.get(url)
    response.raise_for_status()
    return next(f["fields"] for f in FormParser(response.text).forms if f["action"] == action)


def verify(client, cloud, issuer, password, member_password, context, directory):
    from myhelper_companion.cloud_link import snapshot
    from myhelper_companion.orchestration.service import Orchestrator
    from myhelper_companion.repository.indexer import RepositoryIndexer
    from myhelper_companion.storage.database import Database

    if client.get(cloud + "/auth/callback", params={"state": "invalid", "code": "invalid"}).status_code != 401:
        raise RuntimeError("Invalid OIDC state was accepted")
    sign_in(client, cloud, issuer, "staging-user", password)

    start = client.post(cloud + "/device/start", json={"name": "Staging device"})
    start.raise_for_status()
    pairing = start.json()
    form = FormParser(client.get(cloud + "/pair").text).forms[0]
    csrf = form["fields"]["csrf"]
    inspect = client.post(cloud + "/pair/inspect", data={"csrf": csrf, "code": pairing["user_code"]}, headers={"Origin": cloud})
    inspect.raise_for_status()
    approval = FormParser(inspect.text).forms[0]["fields"]
    approved = client.post(cloud + "/pair/approve", data=approval, headers={"Origin": cloud})
    if approved.status_code != 303:
        raise RuntimeError("Pair approval failed")
    claimed = client.post(cloud + "/device/token", json={"device_code": pairing["device_code"]})
    claimed.raise_for_status()
    token = claimed.json()["access_token"]

    project = directory / "sample-project"
    project.mkdir()
    (project / "example.py").write_text("private source\n", encoding="utf-8")
    index = RepositoryIndexer(Database(directory / "local.sqlite3"))
    index.refresh(project)
    Orchestrator(index).create(index.register(project).id, "private request", workflow="engineering")
    payload = snapshot(index.database, token)
    upload = client.post(cloud + "/device/snapshot", json=payload, headers={"Authorization": "Bearer " + token})
    upload.raise_for_status()
    dashboard = client.get(cloud + "/")
    dashboard.raise_for_status()
    if "Staging device" not in dashboard.text or "private request" in dashboard.text or "private source" in dashboard.text:
        raise RuntimeError("Dashboard metadata verification failed")
    device = next(f["fields"] for f in FormParser(dashboard.text).forms if f["action"] == "/devices/revoke")
    csrf = device["csrf"]
    created = client.post(cloud + "/teams/create", data={"csrf": csrf, "name": "Staging team"}, headers={"Origin": cloud})
    if created.status_code != 303:
        raise RuntimeError("Team creation failed")
    team_path = created.headers["location"]
    team = team_path.rsplit("/", 1)[-1]
    invited = client.post(cloud + "/teams/invite", data={"csrf": csrf, "team": team}, headers={"Origin": cloud})
    invited.raise_for_status()
    code = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", invited.text).group(1)
    with httpx.Client(verify=context, trust_env=False, timeout=15, follow_redirects=False) as member:
        sign_in(member, cloud, issuer, "staging-member", member_password)
        if member.get(cloud + team_path).status_code != 404:
            raise RuntimeError("Nonmember accessed the team")
        member_csrf = form_fields(member, cloud + "/teams", "/teams/create")["csrf"]
        joined = member.post(cloud + "/teams/join", data={"csrf": member_csrf, "code": code}, headers={"Origin": cloud})
        if joined.status_code != 303 or "Staging device" in member.get(cloud + team_path).text:
            raise RuntimeError("Team join exposed a private device")
        shared = client.post(cloud + "/teams/share", data={"csrf": csrf, "team": team, "device": device["id"], "enabled": "yes"}, headers={"Origin": cloud})
        if shared.status_code != 303 or "Staging device" not in member.get(cloud + team_path).text:
            raise RuntimeError("Consented team sharing failed")
        details = client.get(cloud + team_path)
        member_id = next(f["fields"]["member"] for f in FormParser(details.text).forms if f["action"] == "/teams/remove")
        removed = client.post(cloud + "/teams/remove", data={"csrf": csrf, "team": team, "member": member_id}, headers={"Origin": cloud})
        if removed.status_code != 303 or member.get(cloud + team_path).status_code != 404:
            raise RuntimeError("Removed member retained access")
    # The owner's device stays shared until its owner withdraws consent.
    unshared = client.post(cloud + "/teams/share", data={"csrf": csrf, "team": team, "device": device["id"], "enabled": "no"}, headers={"Origin": cloud})
    if unshared.status_code != 303 or "Staging device" in client.get(cloud + team_path).text:
        raise RuntimeError("Device sharing withdrawal failed")
    revoke = next(f["fields"] for f in FormParser(dashboard.text).forms if f["action"] == "/devices/revoke")
    if client.post(cloud + "/devices/revoke", data=revoke, headers={"Origin": cloud}).status_code != 303:
        raise RuntimeError("Device revocation failed")
    if client.post(cloud + "/device/snapshot", json=payload, headers={"Authorization": "Bearer " + token}).status_code != 401:
        raise RuntimeError("Revoked token was accepted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cloud-port", type=int, default=18443)
    parser.add_argument("--issuer-port", type=int, default=18444)
    args = parser.parse_args()
    if args.cloud_port == args.issuer_port or any(not 1024 <= p <= 65535 for p in (args.cloud_port, args.issuer_port)):
        parser.error("Choose two distinct unprivileged ports")
    for port in (args.cloud_port, args.issuer_port):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    STAGING.mkdir(exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="cloud-run-", dir=STAGING)).resolve()
    processes, logs = [], []
    success = False
    try:
        certificates(directory)
        cloud = f"https://127.0.0.1:{args.cloud_port}"
        issuer = f"https://127.0.0.1:{args.issuer_port}"
        secret, password, member_password = (secrets.token_urlsafe(32) for _ in range(3))
        system_keys = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "HOME",
                       "USERPROFILE", "LOCALAPPDATA", "LANG", "LC_ALL", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"}
        base_env = {k: v for k, v in os.environ.items() if k.upper() in system_keys}
        identity_env = {**base_env, "STAGE_ISSUER": issuer, "STAGE_CALLBACK": cloud + "/auth/callback",
                        "STAGE_CLIENT_SECRET": secret, "STAGE_PASSWORD": password, "STAGE_MEMBER_PASSWORD": member_password,
                        "STAGE_CERT": str(directory / "server.pem"), "STAGE_KEY": str(directory / "server-key.pem")}
        cloud_env = {**base_env, "MYHELPER_CLOUD_URL": cloud, "MYHELPER_OIDC_ISSUER": issuer,
                     "MYHELPER_OIDC_CLIENT_ID": "myhelper-staging", "MYHELPER_OIDC_CLIENT_SECRET": secret,
                     "MYHELPER_SESSION_SECRET": secrets.token_urlsafe(48), "MYHELPER_CLOUD_DATABASE": str(directory / "cloud.sqlite3"),
                     "SSL_CERT_FILE": str(directory / "ca.pem"), "NO_PROXY": "127.0.0.1,localhost"}
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        def start(command, name, environment):
            log = (directory / (name + ".log")).open("wb")
            logs.append(log)
            process = subprocess.Popen(command, cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT, creationflags=flags)
            processes.append(process)
            return process
        identity = start([shutil.which("node") or "node", str(ROOT / "scripts/staging-oidc/server.mjs")], "identity", identity_env)
        context = ssl.create_default_context(cafile=str(directory / "ca.pem"))
        with httpx.Client(verify=context, trust_env=False, timeout=15, follow_redirects=False) as client:
            wait_ready(client, issuer + "/.well-known/openid-configuration", identity)
            launcher = [sys.executable, "-m", "myhelper_cloud.private_staging", "--cert", str(directory / "server.pem"),
                        "--key", str(directory / "server-key.pem")]
            subprocess.run([*launcher, "--check"], cwd=ROOT, env=cloud_env, check=True,
                           stdout=subprocess.DEVNULL)
            service = start(launcher, "cloud", cloud_env)
            wait_ready(client, cloud + "/healthz", service)
            verify(client, cloud, issuer, password, member_password, context, directory)
        success = True
        print("PASS: TLS-verified OIDC sign-in, pairing, team consent, removal and device revocation")
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        for log in logs:
            log.close()
        if success and directory.parent == STAGING.resolve() and directory.name.startswith("cloud-run-"):
            shutil.rmtree(directory)
        elif not success:
            print(f"Staging diagnostics retained privately in {directory}", file=sys.stderr)


if __name__ == "__main__":
    main()
