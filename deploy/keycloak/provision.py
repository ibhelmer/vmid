#!/usr/bin/env python3
"""Provision a fresh local Keycloak (master admin + separate VMID realm).

Uses the temporary bootstrap service account, via the loopback backend only.
Never emits access tokens, passwords or response bodies to stdout/stderr.
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path


class ProvisionError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def q(value):
    return urllib.parse.quote(str(value), safe="")


class Admin:
    def __init__(self, fqdn, port):
        self.base = f"http://127.0.0.1:{port}"
        self.headers = {"Host": fqdn, "X-Forwarded-Host": fqdn,
                        "X-Forwarded-Proto": "https", "X-Forwarded-Port": "443",
                        "X-Forwarded-For": "127.0.0.1", "Accept": "application/json"}
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.token = None

    def request(self, method, path, body=None, *, form=False, expected=(200,), auth=True):
        headers = dict(self.headers)
        data = None
        if auth:
            if not self.token:
                raise ProvisionError("Missing administrative access token")
            headers["Authorization"] = "Bearer " + self.token
        if body is not None:
            data = (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=30) as response:
                if response.status not in expected:
                    raise ProvisionError(f"Unexpected HTTP {response.status} for {method} {path.split('?')[0]}")
                raw = response.read(2_000_000)
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise ProvisionError(f"HTTP {code} for {method} {path.split('?')[0]}") from None
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            raise ProvisionError(f"Cannot complete {method} {path.split('?')[0]}") from None

    def login_service(self, client, secret):
        response = self.request("POST", "/realms/master/protocol/openid-connect/token",
                                {"grant_type": "client_credentials", "client_id": client,
                                 "client_secret": secret}, form=True, auth=False)
        self.token = response["access_token"]

    def login_admin(self, username, password):
        response = self.request("POST", "/realms/master/protocol/openid-connect/token",
                                {"grant_type": "password", "client_id": "admin-cli",
                                 "username": username, "password": password}, form=True, auth=False)
        self.token = response["access_token"]

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, data):
        return self.request("POST", path, data, expected=(201, 204))

    def put(self, path, data=None):
        return self.request("PUT", path, data, expected=(204,))

    def delete(self, path):
        return self.request("DELETE", path, expected=(204,))


def one(rows, field, value):
    exact = [row for row in rows if row.get(field) == value]
    if len(exact) != 1 or not exact[0].get("id"):
        raise ProvisionError("Expected exactly one newly created resource")
    return exact[0]


def create_user(api, realm, username, password, email, first, last, temporary):
    root = f"/admin/realms/{q(realm)}"
    api.post(root + "/users", {
        "username": username, "firstName": first, "lastName": last,
        "email": email, "emailVerified": False, "enabled": True,
        "credentials": [{"type": "password", "value": password, "temporary": temporary}],
    })
    return one(api.get(root + "/users?exact=true&username=" + q(username)), "username", username)["id"]


def client_rep(config):
    origin = "https://" + config["vmid_fqdn"]
    return {
        "clientId": config["client_id"], "name": "UCNCloud VMID register",
        "enabled": True, "protocol": "openid-connect", "publicClient": False,
        "clientAuthenticatorType": "client-secret", "standardFlowEnabled": True,
        "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
        "serviceAccountsEnabled": False, "authorizationServicesEnabled": False,
        "redirectUris": [origin + "/auth/callback/"], "webOrigins": [origin],
        "rootUrl": origin, "baseUrl": origin + "/", "attributes": {"pkce.code.challenge.method": "S256"},
        "protocolMappers": [{
            "name": "VMID groups", "protocol": "openid-connect",
            "protocolMapper": "oidc-group-membership-mapper", "consentRequired": False,
            "config": {"claim.name": "groups", "full.path": "false", "id.token.claim": "true",
                       "access.token.claim": "false", "userinfo.token.claim": "true",
                       "introspection.token.claim": "false"},
        }],
    }


def write_private(path, data):
    # Fresh files only: prevent symlink following and unexpected overwrites.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")


def provision(api, config, directory):
    master = "/admin/realms/master"
    realm = config["realm"]
    root = "/admin/realms/" + q(realm)
    api.login_service(config["bootstrap_client"], config["bootstrap_secret"])
    # Create and verify permanent master administrator before removing bootstrap.
    admin_id = create_user(api, "master", config["admin_username"], config["admin_password"],
                           config["admin_email"], "Keycloak", "Administrator", False)
    admin_role = api.get(master + "/roles/admin")
    api.post(master + "/users/" + q(admin_id) + "/role-mappings/realm", [admin_role])
    api.login_admin(config["admin_username"], config["admin_password"])
    if api.get(master).get("realm") != "master":
        raise ProvisionError("Permanent master admin verification failed")
    print("Permanent Keycloak administrator: verified.")
    api.post("/admin/realms", {
        "realm": realm, "displayName": "UCNCloud", "enabled": True, "sslRequired": "all",
        "registrationAllowed": False, "resetPasswordAllowed": False,
        "loginWithEmailAllowed": True, "duplicateEmailsAllowed": False,
        "verifyEmail": False, "bruteForceProtected": True,
    })
    if api.get(root).get("realm") != realm:
        raise ProvisionError("Realm verification failed")
    groups = {}
    for name in (config["teacher_group"], config["admin_group"]):
        api.post(root + "/groups", {"name": name})
        groups[name] = one(api.get(root + "/groups?search=" + q(name)), "name", name)["id"]
    api.post(root + "/clients", client_rep(config))
    client_id = one(api.get(root + "/clients?clientId=" + q(config["client_id"])),
                    "clientId", config["client_id"])["id"]
    client = api.get(root + "/clients/" + q(client_id))
    # Confirm the client configuration was persisted before exporting its secret.
    expected = client_rep(config)
    if (client.get("publicClient") is not False or client.get("standardFlowEnabled") is not True
            or client.get("directAccessGrantsEnabled") is not False
            or client.get("redirectUris") != expected["redirectUris"]
            or client.get("attributes", {}).get("pkce.code.challenge.method") != "S256"):
        raise ProvisionError("OIDC client settings did not persist")
    mappers = api.get(root + "/clients/" + q(client_id) + "/protocol-mappers/models")
    if not any(m.get("protocolMapper") == "oidc-group-membership-mapper"
               and m.get("config", {}).get("claim.name") == "groups"
               and m.get("config", {}).get("id.token.claim") == "true"
               and m.get("config", {}).get("full.path") == "false" for m in mappers):
        raise ProvisionError("ID token group mapper not configured")
    secret = api.get(root + "/clients/" + q(client_id) + "/client-secret").get("value")
    if not isinstance(secret, str) or not secret or any(x in secret for x in ("\n", "\r", "'", "\\")):
        raise ProvisionError("OIDC client secret missing or incompatible with dotenv format")
    user_id = create_user(api, realm, config["vmid_admin_username"], config["vmid_admin_password"],
                          config["vmid_admin_email"], "VMID", "Administrator", True)
    api.put(root + "/users/" + q(user_id) + "/groups/" + q(groups[config["admin_group"]]))
    membership = api.get(root + "/users/" + q(user_id) + "/groups")
    if not any(r.get("name") == config["admin_group"] for r in membership):
        raise ProvisionError("Initial VMID administrator group assignment failed")
    # Keep recovery material before deleting the temporary administrator.
    issuer = "https://" + config["sso_fqdn"] + "/realms/" + realm
    profile = {"public_base_url": "https://" + config["vmid_fqdn"], "issuer": issuer,
               "client_id": config["client_id"], "client_secret": secret,
               "scopes": "openid profile email", "claim": "groups",
               "teacher_role": config["teacher_group"], "admin_role": config["admin_group"],
               "oidc_ca_file": config["oidc_ca_file"]}
    write_private(directory / "vmid-oidc.json", profile)
    write_private(directory / "onboarding.json", {
        "keycloak_admin_url": "https://" + config["sso_fqdn"] + "/admin/",
        "keycloak_admin_username": config["admin_username"],
        "keycloak_admin_password": config["admin_password"],
        "vmid_admin_username": config["vmid_admin_username"],
        "vmid_admin_temporary_password": config["vmid_admin_password"],
        "vmid_admin_email": config["vmid_admin_email"],
    })
    bootstrap_id = one(api.get(master + "/clients?clientId=" + q(config["bootstrap_client"])),
                       "clientId", config["bootstrap_client"])["id"]
    api.delete(master + "/clients/" + q(bootstrap_id))
    remaining = api.get(master + "/clients?clientId=" + q(config["bootstrap_client"]))
    if any(row.get("clientId") == config["bootstrap_client"] for row in remaining):
        raise ProvisionError("Temporary bootstrap client was not removed")
    print("Realm, OIDC client, groups and initial VMID administrator: verified. Bootstrap client removed.")


def main():
    directory = Path(sys.argv[1])
    try:
        config = json.loads((directory / "provision-input.json").read_text(encoding="utf-8"))
        # No local requests can target a non-loopback server.
        api = Admin(config["sso_fqdn"], int(config["web_port"]))
        provision(api, config, directory)
    except (ProvisionError, ValueError, KeyError, OSError) as exc:
        # ProvisionError messages are explicitly sanitized; avoid printing other exception values.
        msg = str(exc) if isinstance(exc, ProvisionError) else type(exc).__name__
        print("Provisioning failed: " + msg + ". Preserve the data and recovery files.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
