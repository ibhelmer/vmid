#!/usr/bin/env bash
# Non-destructive installer unit tests. No Docker, network or root needed.
set -Eeuo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [[ -f $script_dir/install.sh ]]; then
    installer="$script_dir/install.sh"
    source "$installer"
else
    installer="$script_dir/../install.sh"
    source "$installer"
fi
n=0
expect() {
    "$@" || { printf 'FAIL: expected success: %s\n' "$*" >&2; exit 1; }
    n=$((n+1))
}
reject() {
    if "$@"; then printf 'FAIL: expected rejection: %s\n' "$*" >&2; exit 1; fi
    n=$((n+1))
}
expect valid_fqdn vmid.example.dk
expect valid_fqdn VMID.ucn.dk
reject valid_fqdn 'vmid.example.dk; include /bad'
reject valid_fqdn '-vmid.example.dk'
reject valid_fqdn 'vmid'
reject valid_fqdn 'vmid.example.dk:443'
expect valid_port 8000
expect valid_port 01024
expect valid_port 65535
reject valid_port 0
reject valid_port 80
reject valid_port 65536
reject valid_port '8000;reboot'
expect valid_value 'opaque$3#value!@%[]'
reject valid_value "unsafe'quote"
reject valid_value 'unsafe\backslash'
reject valid_value $'unsafe\nnewline'
reject valid_value ' leading'
reject valid_value 'REPLACE_secret'
expect valid_https 'https://login.microsoftonline.com/tenant/v2.0'
expect valid_https 'https://[2001:db8::1]:8006'
reject valid_https 'http://example.dk'
reject valid_https 'https://user:secret@example.dk'
reject valid_https 'https://example.dk/?secret=foo'
reject valid_https 'https://'
expect valid_pve_url 'https://pve.example.dk:8006'
expect valid_pve_url 'https://pve.example.dk:8006/api2/json/'
reject valid_pve_url 'https://pve.example.dk:8006/other'
expect valid_scope 'profile openid email'
reject valid_scope 'profile email'
expect valid_token 'vmid-allocator@pve!registry'
reject valid_token 'root@pam'
reject valid_token 'root@pam!bad=name'
expect valid_pve_secret 'secret#123'
reject valid_pve_secret 'bad secret'

# Literal Compose values, empty optional CA, and rejection of shell injection.
expect test "$(env_line TEST 'this$#value!')" = "TEST='this\$#value!'"
expect test "$(env_line OPTIONAL '')" = "OPTIONAL=''"
reject env_line 'BAD;KEY' value
reject env_line KEY "unsafe'quote"

FQDN=vmid.example.dk
TLS_MODE=1
WEB_PORT=8000
TLS_CERT=/etc/ssl/certs/vmid.pem
TLS_KEY=/etc/ssl/private/vmid.pem
nginx_config=$(render_site)
expect grep -Fq 'listen 443 ssl;' <<< "$nginx_config"
expect grep -Fq 'proxy_pass http://127.0.0.1:8000;' <<< "$nginx_config"
expect grep -Fq 'location = /auth/callback/' <<< "$nginx_config"
expect grep -Fq 'access_log off;' <<< "$nginx_config"
expect grep -Fq 'https://vmid.example.dk$request_uri' <<< "$nginx_config"
expect grep -Fq 'X-Forwarded-For $remote_addr;' <<< "$nginx_config"
reject grep -Fq 'acme-challenge' <<< "$nginx_config"
TLS_MODE=2
challenge_config=$(render_http challenge)
expect grep -Fq 'acme-challenge' <<< "$challenge_config"
expect grep -Fq 'try_files $uri =404;' <<< "$challenge_config"
expect grep -Fq 'return 503;' <<< "$challenge_config"
reject grep -Fq 'listen 443' <<< "$challenge_config"

# Generated data and a synthetic health response are tested without network.
DJANGO_KEY=$(printf '%064d' 1)
DB_PASSWORD=synthetic-db
OIDC_ISSUER=https://id.example.dk/realm
OIDC_CLIENT_ID=synthetic-client
OIDC_CLIENT_SECRET='synthetic$#secret!'
OIDC_SCOPES='openid profile email'
OIDC_CLAIM=roles
TEACHER_ROLE=VMID.Teacher
ADMIN_ROLE=VMID.Admin
PVE_URL=https://pve.example.dk:8006
PVE_TOKEN_ID=vmid@pve!registry
PVE_TOKEN_SECRET=synthetic-token
PVE_CA_CONTAINER=''
env_config=$(write_env)
expect grep -Fxq "OIDC_CLIENT_SECRET='synthetic\$#secret!'" <<< "$env_config"
expect grep -Fxq "PVE_CA_FILE=''" <<< "$env_config"
expect grep -Fxq "PUBLIC_BASE_URL='https://vmid.example.dk'" <<< "$env_config"
curl() { printf '%s' '{"status": "ok"}'; }
expect test "$(health_check 'http://ignored')" = '{"status": "ok"}'
curl() { printf '%s' '{"status":"unavailable"}'; }
reject bash -c 'source "$1"; curl() { printf "%s" "not healthy"; }; health_check ignored' _ "$installer" 2>/dev/null
# Check real TLS certificate/key validation with disposable local material.
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
TLS_CERT=$tmp/test-cert.pem
TLS_KEY=$tmp/test-key.pem
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=$FQDN" \
    -addext "subjectAltName=DNS:$FQDN" -keyout "$TLS_KEY" -out "$TLS_CERT" >/dev/null 2>&1
expect verify_cert
reject bash -c 'source "$1"; FQDN=wrong.example.dk; TLS_CERT=$2; TLS_KEY=$3; verify_cert' \
    _ "$installer" "$TLS_CERT" "$TLS_KEY" 2>/dev/null
printf 'PASS: %s installer checks\n' "$n" 
