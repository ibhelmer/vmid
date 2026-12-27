"""Read-only API adapter preserved from UCNCloud VMID Allocator v1.0."""
import os
import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request

class AllocatorError(Exception):
    """Expected API error."""

class APIError(AllocatorError):
    def __init__(self, path, status, message):
        super().__init__(f"Proxmox API {path}: HTTP {status}: {message}")
        self.status = status
        self.message = message

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward API credentials to a redirect target."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class ProxmoxAPI:
    """Minimal authenticated client. Only read-only GET requests."""
    def __init__(self, url, token_id, token_secret, ca_file=None, timeout=10):
        try:
            u = urllib.parse.urlsplit(url.strip())
            if (u.scheme != "https" or not u.hostname or u.username or u.password
                or u.query or u.fragment or u.path.rstrip("/") not in ("", "/api2/json")):
                raise ValueError("URL must be https://host[:8006] without credentials/query")
            _ = u.port  # validates malformed ports
        except ValueError as exc:
            raise AllocatorError(f"Invalid PVE_URL: {exc}") from exc
        if not re.fullmatch(r"[^\s!=@]+@[^\s!=@]+![^\s!=@]+", token_id):
            raise AllocatorError("PVE_TOKEN_ID must look like user@realm!tokenname")
        if not token_secret or token_secret.startswith("REPLACE_") or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in token_secret):
            raise AllocatorError("PVE_TOKEN_SECRET must be nonempty and contain no whitespace")
        self.base = f"https://{u.netloc}/api2/json"
        self.authorization = f"PVEAPIToken={token_id}={token_secret}"
        self._secret = token_secret
        self.timeout = timeout
        try:
            tls = ssl.create_default_context(cafile=ca_file or None)
        except (OSError, ssl.SSLError) as exc:
            raise AllocatorError(f"Cannot load TLS CA certificate: {exc}") from exc
        self.opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=tls))

    @classmethod
    def from_env(cls):
        required = ("PVE_URL", "PVE_TOKEN_ID", "PVE_TOKEN_SECRET")
        missing = [key for key in required if not os.environ.get(key)]
        if missing:
            raise AllocatorError("Missing environment variables: " + ", ".join(missing))
        return cls(*(os.environ[k] for k in required), ca_file=os.environ.get("PVE_CA_FILE"))

    def get(self, path, params=None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url, method="GET",
            headers={"Authorization": self.authorization, "Accept": "application/json"},
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            # Preserve the specific error for /cluster/nextid conflict handling.
            # Do not log request headers, tokens or arbitrary full HTML pages.
            try:
                payload = json.loads(exc.read(65536))
                errors = payload.get("errors", {}) if isinstance(payload, dict) else {}
                if isinstance(errors, dict) and errors:
                    detail = "; ".join(f"{key}: {value}" for key, value in errors.items())
                else:
                    detail = str(payload.get("message", exc.reason)) if isinstance(payload, dict) else str(exc.reason)
            except (ValueError, OSError):
                detail = str(exc.reason)
            finally:
                exc.close()
            # Defense in depth: no credential leakage in exception output.
            detail = detail.replace(self.authorization, "[REDACTED]").replace(self._secret, "[REDACTED]")
            raise APIError(path, exc.code, detail[:500]) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AllocatorError(f"Cannot contact Proxmox API {path}: {exc}") from None
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or "data" not in payload:
                raise ValueError("missing 'data'")
            return payload["data"]
        except (ValueError, TypeError):
            raise AllocatorError(f"Invalid JSON response from Proxmox API {path}") from None

    def resources(self):
        rows = self.get("/cluster/resources", {"type": "vm"})
        if not isinstance(rows, list):
            raise AllocatorError("Unexpected /cluster/resources response")
        resources = {}
        for row in rows:
            if not isinstance(row, dict):
                raise AllocatorError("Invalid resource in cluster inventory")
            if row.get("type") not in ("qemu", "lxc"):
                continue
            try:
                vmid = int(row["vmid"])
            except (KeyError, ValueError, TypeError):
                raise AllocatorError("Invalid VMID in cluster inventory") from None
            if not 100 <= vmid <= 999999999:
                raise AllocatorError("VMID outside Proxmox range in cluster inventory")
            resources[vmid] = row
        return resources

    def is_available(self, vmid):
        """Check exact ID cluster-wide; do not interpret an arbitrary 400 as occupied."""
        try:
            result = self.get("/cluster/nextid", {"vmid": vmid})
        except APIError as exc:
            msg = exc.message.lower()
            if exc.status in (400, 409) and re.search(
                rf"\b(?:vm|guest id)\s+{vmid}\s+(?:already exists|is already in use)\b", msg
            ):
                return False
            # Permission, configuration, policy or other errors must stop allocation.
            raise
        if str(result) != str(vmid):
            raise AllocatorError(f"Proxmox did not confirm the requested VMID {vmid}")
        return True

