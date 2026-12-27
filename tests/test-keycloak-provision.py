#!/usr/bin/env python3
"""Unit tests for local Keycloak provisioning, with a simulated admin API."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

path = Path(__file__).resolve().parents[1] / "deploy/keycloak/provision.py"
spec = importlib.util.spec_from_file_location("provision", path)
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


def config():
    return dict(sso_fqdn="sso.example.dk", web_port=8080, vmid_fqdn="vmid.example.dk",
                realm="ucncloud", client_id="ucncloud-vmid", teacher_group="ucncloud-teachers",
                admin_group="ucncloud-admins", bootstrap_client="bootstrap",
                bootstrap_secret="fake-bootstrap", admin_username="kc-admin", admin_password="fake-admin",
                admin_email="kc@example.dk", vmid_admin_username="vmid-admin",
                vmid_admin_password="fake-vmid", vmid_admin_email="vmid@example.dk", oidc_ca_file="")


class FakeAPI:
    def __init__(self, cfg):
        self.cfg = cfg
        self.calls = []
        self.deleted = False
        self.client = None
        self.bad_mapper = False
    def login_service(self, client, secret):
        self.calls.append(("bootstrap", client))
    def login_admin(self, username, password):
        self.calls.append(("permanent", username))
    def post(self, path, data):
        self.calls.append(("POST", path))
        if path.endswith("/clients"):
            self.client = data
    def put(self, path, data=None):
        self.calls.append(("PUT", path))
    def delete(self, path):
        self.calls.append(("DELETE", path))
        self.deleted = True
    def get(self, path):
        self.calls.append(("GET", path))
        if path == "/admin/realms/master":
            return {"realm": "master"}
        if path == "/admin/realms/ucncloud":
            return {"realm": "ucncloud"}
        if path.endswith("roles/admin"):
            return {"id": "role-admin", "name": "admin"}
        if "/users?exact=true&username=" in path:
            username = path.split("=")[-1]
            return [{"id": username+"-uuid", "username": username}]
        if "/groups?search=" in path:
            name = path.split("=")[-1]
            return [{"id": name+"-uuid", "name": name}]
        if path.endswith("/clients?clientId=ucncloud-vmid"):
            return [{"id": "vmid-client-uuid", "clientId": "ucncloud-vmid"}]
        if path.endswith("/clients/vmid-client-uuid"):
            return self.client
        if path.endswith("/protocol-mappers/models"):
            return [] if self.bad_mapper else self.client["protocolMappers"]
        if path.endswith("/client-secret"):
            return {"value": "synthetic-client-secret"}
        if path.endswith("/users/vmid-admin-uuid/groups"):
            return [{"name": "ucncloud-admins"}]
        if path.endswith("/clients?clientId=bootstrap"):
            return [] if self.deleted else [{"id": "bootstrap-uuid", "clientId": "bootstrap"}]
        raise AssertionError(path)


class ProvisionTests(unittest.TestCase):
    def test_exact_callback(self):
        rep = p.client_rep(config())
        self.assertEqual(rep["redirectUris"], ["https://vmid.example.dk/auth/callback/"])
        self.assertEqual(rep["webOrigins"], ["https://vmid.example.dk"])
        self.assertFalse(rep["publicClient"])
        self.assertFalse(rep["directAccessGrantsEnabled"])
        self.assertFalse(rep["implicitFlowEnabled"])
        self.assertFalse(rep["serviceAccountsEnabled"])
        self.assertEqual(rep["attributes"]["pkce.code.challenge.method"], "S256")

    def test_group_mapper(self):
        mapper = p.client_rep(config())["protocolMappers"][0]
        self.assertEqual(mapper["protocolMapper"], "oidc-group-membership-mapper")
        self.assertEqual(mapper["config"]["claim.name"], "groups")
        self.assertEqual(mapper["config"]["full.path"], "false")
        self.assertEqual(mapper["config"]["id.token.claim"], "true")

    def test_provision_flow_and_files(self):
        api = FakeAPI(config())
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            p.provision(api, config(), directory)
            profile = json.loads((directory / "vmid-oidc.json").read_text())
            self.assertEqual(profile["issuer"], "https://sso.example.dk/realms/ucncloud")
            self.assertEqual(profile["client_secret"], "synthetic-client-secret")
            self.assertEqual(profile["teacher_role"], "ucncloud-teachers")
            self.assertEqual(profile["admin_role"], "ucncloud-admins")
            self.assertEqual(profile["public_base_url"], "https://vmid.example.dk")
            for name in ("vmid-oidc.json", "onboarding.json"):
                self.assertEqual((directory / name).stat().st_mode & 0o777, 0o600)
            self.assertNotIn("bootstrap", (directory/"onboarding.json").read_text())
            self.assertIn(("PUT", "/admin/realms/ucncloud/users/vmid-admin-uuid/groups/ucncloud-admins-uuid"), api.calls)
            self.assertLess(api.calls.index(("permanent", "kc-admin")),
                            api.calls.index(("DELETE", "/admin/realms/master/clients/bootstrap-uuid")))
            self.assertTrue(api.deleted)

    def test_fail_closed_missing_mapper(self):
        api = FakeAPI(config()); api.bad_mapper = True
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(p.ProvisionError):
                p.provision(api, config(), Path(tmp))
            self.assertFalse(api.deleted)
            self.assertFalse((Path(tmp)/"vmid-oidc.json").exists())

    def test_private_file_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"file.json"
            p.write_private(path, {"a": 1})
            with self.assertRaises(FileExistsError):
                p.write_private(path, {"a": 2})
            self.assertEqual(json.loads(path.read_text()), {"a": 1})

    def test_api_always_uses_loopback(self):
        api = p.Admin("sso.example.dk", 8080)
        self.assertEqual(api.base, "http://127.0.0.1:8080")
        self.assertEqual(api.headers["X-Forwarded-Proto"], "https")
        self.assertEqual(api.headers["Host"], "sso.example.dk")

if __name__ == "__main__":
    unittest.main()
