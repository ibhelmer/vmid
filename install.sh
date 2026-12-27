#!/usr/bin/env bash
# UCNCloud VMID register — interactive fresh installation on Ubuntu 26.04 LTS.
# Copyright (c) 2026 Ib Helmer Nielsen. Licensed under Apache-2.0.
set -Eeuo pipefail
set +x
umask 077

APP_DIR=/opt/ucncloud-vmid
PROJECT=ucncloud-vmid
REPO=https://github.com/ibhelmer/vmid.git
SITE=/etc/nginx/sites-available/ucncloud-vmid.conf
LINK=/etc/nginx/sites-enabled/ucncloud-vmid.conf
WEBROOT=/var/lib/ucncloud-vmid/acme
STEP=initialisation
SITE_ENABLED=0
SITE_CREATED=0
SUCCESS=0

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
log() { printf '\n==> %s\n' "$*"; }
usage() {
    cat <<'HELP'
UCNCloud VMID — Ubuntu 26.04 LTS fresh installer
Usage: sudo bash install.sh
       bash install.sh --help

Installs Docker Compose, Django, PostgreSQL, a shared host Nginx and optional Certbot.
Requires Ubuntu server, DNS name, an OIDC client (or local Keycloak profile),
Proxmox read-only API token and either a trusted certificate or public ACME.
No firewall changes. Other Nginx sites are retained; existing VMID deployment is not overwritten.
Review the script and README before running as root.
HELP
}
valid_value() {
    [[ -n $1 && $1 != REPLACE_* && $1 != *"'"* && $1 != *\\* && $1 != *[[:cntrl:]]* && $1 != [[:space:]]* && $1 != *[[:space:]] ]]
}
valid_fqdn() {
    local re='^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$'
    [[ ${#1} -le 253 && $1 =~ $re ]]
}
valid_port() {
    [[ $1 =~ ^[0-9]{1,5}$ ]] && (( 10#$1 >= 1024 && 10#$1 <= 65535 ))
}
valid_path() { [[ $1 =~ ^/[a-zA-Z0-9._/-]+$ && -f $1 && -r $1 ]]; }
valid_https() {
    local re='^https://([a-zA-Z0-9.-]+|\[[0-9a-fA-F:]+\])(:[0-9]{1,5})?(/[^[:space:]?#]*)?$'
    [[ $1 =~ $re ]] && valid_value "$1"
}
valid_pve_url() {
    valid_https "$1" && [[ $1 =~ ^https://[^/]+(/api2/json)?/?$ ]]
}
valid_token() { [[ $1 =~ ^[^[:space:]!=@]+@[^[:space:]!=@]+![^[:space:]!=@]+$ ]] && valid_value "$1"; }
valid_scope() { valid_value "$1" && [[ " $1 " == *" openid "* ]]; }
valid_email() { [[ $1 =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]] && valid_value "$1"; }
valid_pve_secret() { valid_value "$1" && [[ $1 != *[[:space:]]* ]]; }
valid_choice_tls() { [[ $1 == 1 || $1 == 2 ]]; }
valid_choice_provider() { [[ $1 == 1 || $1 == 2 || $1 == 3 ]]; }

# Input is never evaluated by a shell. Dotenv single-quoted values are literal
# in Compose; unsupported single quotes, backslashes and controls are rejected.
ask() {
    local name=$1 label=$2 default=$3 validator=$4 hidden=${5:-0} answer
    while true; do
        if [[ $hidden == 1 ]]; then
            IFS= read -r -s -p "$label: " answer || die "Input aborted."
            printf '\n'
        else
            IFS= read -r -p "$label${default:+ [$default]}: " answer || die "Input aborted."
            answer=${answer:-$default}
        fi
        if "$validator" "$answer"; then
            printf -v "$name" '%s' "$answer"
            return
        fi
        printf 'Invalid value. Try again (no single quotes, backslashes or control characters).\n' >&2
    done
}
yesno() {
    local a
    IFS= read -r -p "$1 [y/N]: " a || die "Input aborted."
    [[ $a =~ ^[yY]([eE][sS])?$ ]]
}
env_line() {
    local key=$1 value=$2
    [[ $key =~ ^[A-Z_][A-Z0-9_]*$ ]] || return 1
    [[ -z $value ]] || valid_value "$value" || return 1
    printf "%s='%s'\n" "$key" "$value"
}
write_env() {
    env_line DJANGO_SECRET_KEY "$DJANGO_KEY"
    env_line PUBLIC_BASE_URL "https://$FQDN"
    env_line WEB_PORT "$WEB_PORT"
    env_line POSTGRES_DB vmid
    env_line POSTGRES_USER vmid
    env_line POSTGRES_PASSWORD "$DB_PASSWORD"
    env_line OIDC_ISSUER "$OIDC_ISSUER"
    env_line OIDC_CLIENT_ID "$OIDC_CLIENT_ID"
    env_line OIDC_CLIENT_SECRET "$OIDC_CLIENT_SECRET"
    env_line OIDC_SCOPES "$OIDC_SCOPES"
    env_line OIDC_GROUP_CLAIM "$OIDC_CLAIM"
    env_line OIDC_TEACHER_GROUP "$TEACHER_ROLE"
    env_line OIDC_ADMIN_GROUP "$ADMIN_ROLE"
    env_line PVE_URL "$PVE_URL"
    env_line PVE_TOKEN_ID "$PVE_TOKEN_ID"
    env_line PVE_TOKEN_SECRET "$PVE_TOKEN_SECRET"
    env_line PVE_CA_FILE "$PVE_CA_CONTAINER"
    if [[ -n ${OIDC_CA_CONTAINER:-} ]]; then
        env_line REQUESTS_CA_BUNDLE "$OIDC_CA_CONTAINER"
    fi
}
compose() {
    # Ignore ambient DOCKER_HOST/CONTEXT and .env variable overrides.
    env -i PATH="$PATH" HOME=/root docker --host unix:///var/run/docker.sock compose --project-name "$PROJECT" \
        --project-directory "$APP_DIR" --env-file "$APP_DIR/.env" "$@"
}
local_docker() { env -i PATH="$PATH" HOME=/root docker --host unix:///var/run/docker.sock "$@"; }

# Read the root-owned local Keycloak profile as data (never source it).
# The exact VMID hostname is checked because Keycloak registered one callback.
load_keycloak_profile() {
    local profile=${1:-/opt/ucncloud-keycloak/vmid-oidc.json} data
    command -v python3 >/dev/null || die "Local Keycloak profile requires Python 3."
    data=$(python3 - "$profile" "$FQDN" <<'PYPROFILE'
import json, os, stat, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    def private_file(path):
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o077:
            raise ValueError("profile/recovery marker must be a root-owned private regular file")
    private_file(p)
    private_file(p.parent / "ready")
    parent = p.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o077:
        raise ValueError("profile directory must be root-only")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    if cfg["public_base_url"] != "https://" + sys.argv[2]:
        raise ValueError("VMID DNS name does not match registered redirect URI")
    keys = ("issuer","client_id","client_secret","scopes","claim","teacher_role","admin_role","oidc_ca_file")
    values = [cfg[key] for key in keys]
    for i, value in enumerate(values):
        if not isinstance(value, str) or (not value and i != 7):
            raise ValueError("missing profile value")
        if any(ord(c) < 32 or ord(c) == 127 or c in "'\\" for c in value) or value != value.strip():
            raise ValueError("unsupported profile value")
    if values[-1]:
        ca = p.parent / "certs" / "oidc-ca.pem"
        if values[-1] != str(ca):
            raise ValueError("unknown CA path")
        private_file(ca)
    # A sentinel avoids losing an empty last value in command substitution.
    print("\n".join(values + ["END"]))
except Exception as exc:
    print("Cannot load local Keycloak profile: " + (str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else type(exc).__name__), file=sys.stderr)
    sys.exit(1)
PYPROFILE
    ) || die "Install and verify Keycloak first, and use the exact registered VMID DNS name."
    local -a v
    mapfile -t v <<< "$data"
    [[ ${#v[@]} == 9 && ${v[8]} == END ]] || die "Malformed Keycloak profile."
    OIDC_ISSUER=${v[0]}
    OIDC_CLIENT_ID=${v[1]}
    OIDC_CLIENT_SECRET=${v[2]}
    OIDC_SCOPES=${v[3]}
    OIDC_CLAIM=${v[4]}
    TEACHER_ROLE=${v[5]}
    ADMIN_ROLE=${v[6]}
    OIDC_CA=${v[7]}
    [[ $OIDC_CA == "" || -r $OIDC_CA ]] || die "OIDC private CA is unreadable."
    valid_https "$OIDC_ISSUER" && valid_value "$OIDC_CLIENT_ID" && valid_value "$OIDC_CLIENT_SECRET" &&
        valid_scope "$OIDC_SCOPES" && valid_value "$OIDC_CLAIM" &&
        valid_value "$TEACHER_ROLE" && valid_value "$ADMIN_ROLE" || die "Invalid Keycloak profile values."
    unset data v
    printf 'Loaded local Keycloak profile (issuer: %s; client: %s). Secret hidden.\n' "$OIDC_ISSUER" "$OIDC_CLIENT_ID"
}

render_http() {
    cat <<EOF
server {
    listen 80;
    server_name $FQDN;
EOF
    if [[ $TLS_MODE == 2 ]]; then
        cat <<EOF
    location ^~ /.well-known/acme-challenge/ { root $WEBROOT; try_files \$uri =404; }
EOF
    fi
    if [[ $1 == challenge ]]; then
        printf '    location / { return 503; }\n'
    else
        printf '    location / { return 301 https://%s$request_uri; }\n' "$FQDN"
    fi
    printf '}\n'
}
render_proxy() {
    cat <<EOF
        proxy_pass http://127.0.0.1:$WEB_PORT;
        proxy_http_version 1.1;
        proxy_set_header Host $FQDN;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host "";
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_read_timeout 65s;
EOF
}
render_site() {
    render_http final
    cat <<EOF
server {
    listen 443 ssl;
    server_name $FQDN;
    ssl_certificate $TLS_CERT;
    ssl_certificate_key $TLS_KEY;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 256k;
    location / {
EOF
    render_proxy
    cat <<'EOF'
    }
    location = /auth/callback/ {
        access_log off;
EOF
    render_proxy
    printf '    }\n}\n'
}
validate_nginx_config() {
    local output
    if ! output=$(nginx -t 2>&1); then
        printf '%s\n' "$output" >&2
        die "Nginx configuration test failed."
    fi
    printf '%s\n' "$output"
    # Nginx can report a conflicting virtual host as a warning, not an error.
    if grep -Fq "conflicting server name \"$FQDN\"" <<< "$output"; then
        die "Nginx reports a conflicting virtual host for $FQDN."
    fi
}
assert_site_loaded() {
    local dump
    dump=$(nginx -T 2>/dev/null) || die "Cannot inspect loaded Nginx configuration."
    if ! grep -Fxq "# configuration file $LINK:" <<< "$dump" &&
       ! grep -Fxq "# configuration file $SITE:" <<< "$dump"; then
        die "New site is not included by nginx.conf. Review the Ubuntu site include."
    fi
}
enable_site() {
    if [[ $SITE_ENABLED == 0 ]]; then
        ln -s "$SITE" "$LINK"
        SITE_ENABLED=1
    fi
    validate_nginx_config
    assert_site_loaded
    systemctl enable --now nginx
    systemctl reload nginx
}
cleanup() {
    local status=$?
    if (( SUCCESS == 0 && status != 0 )); then
        printf '\nInstallation stopped during: %s (exit %s).\n' "$STEP" "$status" >&2
        if (( SITE_ENABLED == 1 )); then
            rm -f -- "$LINK"
            if nginx -t >/dev/null 2>&1; then systemctl reload nginx || true; fi
            printf 'Disabled the new Nginx site; no other sites changed.\n' >&2
        fi
        if (( SITE_CREATED == 1 )); then
            printf 'New site configuration retained at %s.\n' "$SITE" >&2
        fi
        if [[ -d $APP_DIR ]]; then
            printf 'Files, credentials and database are retained at %s.\n' "$APP_DIR" >&2
            printf 'Do not delete the database volume or rerun blindly. See README recovery steps.\n' >&2
        fi
    fi
}
setup_renewal() {
    local expected='#!/bin/sh
nginx -t && systemctl reload nginx'
    # Reuse the installer hook if it exists and is the known reload hook.
    local old_hook=/etc/letsencrypt/renewal-hooks/deploy/ucncloud-vmid-nginx.sh
    local shared_hook=/etc/letsencrypt/renewal-hooks/deploy/ucncloud-apps-nginx.sh
    if [[ -f $old_hook && ! -L $old_hook && -x $old_hook && $(cat "$old_hook") == "$expected" ]]; then
        :
    elif [[ -e $shared_hook || -L $shared_hook ]]; then
        [[ -f $shared_hook && ! -L $shared_hook && -x $shared_hook && $(cat "$shared_hook") == "$expected" ]] ||
            die "An unrecognised shared renewal hook exists; review it manually."
    else
        install -d -m 0755 "$(dirname "$shared_hook")"
        (set -o noclobber; printf '%s\n' "$expected" > "$shared_hook")
        chmod 0755 "$shared_hook"
    fi
    systemctl enable --now certbot.timer
}
verify_cert() {
    openssl x509 -in "$TLS_CERT" -noout -checkend 0 >/dev/null ||
        die "Certificate has expired or is invalid."
    LC_ALL=C openssl x509 -in "$TLS_CERT" -noout -checkhost "$FQDN" | grep -q 'does match certificate' ||
        die "Certificate does not match $FQDN."
    local cert_pub key_pub
    cert_pub=$(openssl x509 -in "$TLS_CERT" -pubkey -noout | openssl pkey -pubin -outform DER | sha256sum)
    key_pub=$(openssl pkey -in "$TLS_KEY" -passin pass: -pubout -outform DER | sha256sum)
    [[ $cert_pub == "$key_pub" ]] || die "Certificate and unencrypted private key do not match."
}
health_check() {
    local response
    response=$(curl --noproxy '*' --fail --silent --show-error --max-time 15 "$@") || die "Health request failed."
    local re='^\{[[:space:]]*"status"[[:space:]]*:[[:space:]]*"ok"[[:space:]]*\}$'
    if ! [[ $response =~ $re ]]; then
        die "Unexpected health response."
    fi
    printf '%s\n' "$response"
}
preflight_integrations() {
    # Same runtime, certificate bundle and network as the application.
    # No client secret sent to discovery; no write calls to Proxmox.
    compose run --rm --no-deps -T --entrypoint python web - <<'PY'
import os
import sys
import urllib.parse
import requests
from registry.proxmox import ProxmoxAPI

def https(value, origin=False):
    u = urllib.parse.urlsplit(value)
    _ = u.port
    if (u.scheme != "https" or not u.hostname or u.username or u.password
            or u.query or u.fragment or (origin and u.path not in ("", "/", "/api2/json", "/api2/json/"))):
        raise ValueError("Invalid HTTPS URL")

try:
    issuer = os.environ["OIDC_ISSUER"]
    https(issuer)
    r = requests.get(issuer.rstrip("/") + "/.well-known/openid-configuration",
                     timeout=(5, 15), allow_redirects=False)
    if r.status_code != 200:
        raise ValueError("Unexpected discovery response")
    metadata = r.json()
    if metadata.get("issuer") != issuer:
        raise ValueError("Issuer must match the discovery document exactly")
    for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        https(metadata[field])
    print("OIDC discovery: OK (client registration and login still need a browser test).")
except Exception as exc:
    print(f"OIDC discovery failed: {type(exc).__name__}. Check issuer, DNS and trusted TLS.", file=sys.stderr)
    sys.exit(1)
try:
    https(os.environ["PVE_URL"], origin=True)
    api = ProxmoxAPI.from_env()
    resources = api.resources()
    print(f"Proxmox inventory: OK ({len(resources)} visible VM/CT IDs; verify scope against cluster inventory).")
    # Check the precise-ID endpoint without allocating or creating any VM.
    for candidate in range(999999999, 999999989, -1):
        if candidate not in resources and api.is_available(candidate):
            print("Proxmox precise VMID availability check: OK (read-only).")
            break
    else:
        raise ValueError("No verifiably free test ID in the test range")
except Exception as exc:
    print(f"Proxmox API failed: {type(exc).__name__}. Check URL, token, ACL and CA.", file=sys.stderr)
    sys.exit(1)
PY
}

main() {
    if [[ ${1:-} == --help || ${1:-} == -h ]]; then usage; return; fi
    (( $# == 0 )) || die "Unknown argument; use --help."
    [[ $EUID == 0 ]] || die "Run using sudo bash install.sh."
    [[ -t 0 ]] || die "An interactive terminal is required."
    # shellcheck disable=SC1091
    source /etc/os-release
    [[ ${ID:-} == ubuntu && ${VERSION_ID:-} == 26.04 ]] || die "This installer targets Ubuntu 26.04 LTS only."
    # Do not let simultaneous fresh installers race over the same files or database.
    exec 9>/run/ucncloud-vmid-install.lock
    flock -n 9 || die "Another VMID installer is running."
    [[ ! -e $APP_DIR && ! -L $APP_DIR && ! -e $SITE && ! -L $SITE && ! -e $LINK && ! -L $LINK ]] ||
        die "An installation path or Nginx site already exists; fresh install only."
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    STEP="collect configuration"
    log "UCNCloud VMID installation"
    printf 'Use an existing OIDC web application and dedicated read-only Proxmox API token.\n'
    ask FQDN "Public application DNS name (FQDN, no scheme)" "" valid_fqdn
    FQDN=${FQDN,,}
    ask WEB_PORT "Local web port" 8000 valid_port
    WEB_PORT=$((10#$WEB_PORT))
    printf 'Register the exact OIDC redirect URI: https://%s/auth/callback/\n' "$FQDN"
    printf 'Use confidential web client, authorization code flow with PKCE and array-valued ID-token roles.\n'
    printf 'OIDC provider: 1 = Microsoft Entra ID, 2 = generic OIDC, 3 = installed local Keycloak.\n'
    provider_default=2
    if [[ -f /opt/ucncloud-keycloak/ready ]]; then provider_default=3; fi
    ask PROVIDER "Provider" "$provider_default" valid_choice_provider
    OIDC_CA=""
    OIDC_CA_CONTAINER=""
    if [[ $PROVIDER == 3 ]]; then
        load_keycloak_profile
        if [[ -n $OIDC_CA ]]; then OIDC_CA_CONTAINER=/certs/oidc-ca-bundle.pem; fi
    else
        ask OIDC_ISSUER "Exact HTTPS issuer from OIDC discovery metadata" "" valid_https
        ask OIDC_CLIENT_ID "OIDC client ID" "" valid_value
        ask OIDC_CLIENT_SECRET "OIDC client secret (hidden; use secret value, not secret ID)" "" valid_value 1
        ask OIDC_SCOPES "OIDC scopes" "openid profile email" valid_scope
        if [[ $PROVIDER == 1 ]]; then
            ask OIDC_CLAIM "ID-token array claim" roles valid_value
            ask TEACHER_ROLE "Teacher app role value" VMID.Teacher valid_value
            ask ADMIN_ROLE "Admin app role value" VMID.Admin valid_value
        else
            ask OIDC_CLAIM "ID-token array claim" groups valid_value
            ask TEACHER_ROLE "Teacher group/role value" ucncloud-teachers valid_value
            ask ADMIN_ROLE "Admin group/role value" ucncloud-admins valid_value
        fi
    fi
    [[ $TEACHER_ROLE != "$ADMIN_ROLE" ]] || die "Teacher/admin role values must differ."
    ask PVE_URL "Proxmox HTTPS URL (e.g. https://pve1.example.dk:8006)" "" valid_pve_url
    ask PVE_TOKEN_ID "Proxmox token ID (user@realm!tokenname)" "" valid_token
    ask PVE_TOKEN_SECRET "Proxmox API token secret (hidden)" "" valid_pve_secret 1
    PVE_CA=""
    PVE_CA_CONTAINER=""
    if yesno "Use a Proxmox/private CA PEM file already copied to this server?"; then
        ask PVE_CA "Absolute path to public CA PEM (not a private key)" "" valid_path
        PVE_CA_CONTAINER=/certs/pve-root-ca.pem
    fi
    printf 'HTTPS: 1 = existing trusted certificate/key, 2 = Let\x27s Encrypt (public DNS, inbound TCP 80/443).\n'
    ask TLS_MODE "HTTPS mode" 1 valid_choice_tls
    WEB_CA=""
    if [[ $TLS_MODE == 1 ]]; then
        ask TLS_CERT "Absolute path to full-chain certificate PEM" "" valid_path
        ask TLS_KEY "Absolute path to unencrypted private-key PEM" "" valid_path
        if yesno "Use a private CA PEM for the final HTTPS test?"; then
            ask WEB_CA "Absolute path to trusted public CA PEM" "" valid_path
        fi
    else
        ask ACME_EMAIL "Let’s Encrypt account email" "" valid_email
        printf 'Terms: https://letsencrypt.org/repository/\n'
        yesno "Do you accept the Let's Encrypt subscriber agreement?" || die "Terms not accepted."
        TLS_CERT=/etc/letsencrypt/live/$FQDN/fullchain.pem
        TLS_KEY=/etc/letsencrypt/live/$FQDN/privkey.pem
        [[ ! -e /etc/letsencrypt/live/$FQDN && ! -e /etc/letsencrypt/renewal/$FQDN.conf ]] ||
            die "Existing certificate found. Use an existing certificate instead."
    fi
    printf '\nInstall location: %s\nURL: https://%s\nLocal port: %s\nProxmox: %s\nOIDC issuer: %s\n' \
        "$APP_DIR" "$FQDN" "$WEB_PORT" "$PVE_URL" "$OIDC_ISSUER"
    printf 'PostgreSQL and Django secrets will be generated. No firewall changes or VM creation.\n'
    yesno "Proceed with package installation, database and Nginx setup?" || { SUCCESS=1; log "Cancelled; no changes made."; return; }

    STEP="install operating-system packages"
    log "Installing Ubuntu packages (no distribution upgrade)"
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends git ca-certificates curl openssl iproute2
    # Keep an already installed host Nginx and its other virtual hosts.
    if ! command -v nginx >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends nginx
    fi
    if ! command -v docker >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends docker.io docker-compose-v2
    elif ! local_docker compose version >/dev/null 2>&1; then
        if dpkg-query -W -f='${Status}' docker.io 2>/dev/null | grep -q 'install ok installed'; then
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends docker-compose-v2
        else
            die "Existing Docker needs Compose v2; install its matching plugin and restart installation."
        fi
    fi
    if [[ $TLS_MODE == 2 ]]; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends certbot
    fi
    systemctl enable --now docker
    local_docker info >/dev/null
    local_docker compose version
    local_docker compose up --help | grep -- '--wait-timeout' >/dev/null || die "Docker Compose v2 with --wait-timeout is required."
    if [[ -n $(local_docker ps -aq --filter "label=com.docker.compose.project=$PROJECT") ]] ||
       [[ -n $(local_docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT") ]] ||
       [[ -n $(local_docker network ls -q --filter "label=com.docker.compose.project=$PROJECT") ]] ||
       local_docker volume inspect "${PROJECT}_postgres_data" >/dev/null 2>&1; then
        die "Existing Docker project resources found; protect the database and recover manually."
    fi
    [[ -z $(ss -H -ltn "sport = :$WEB_PORT") ]] || die "Local port $WEB_PORT is in use."
    [[ -d /etc/nginx/sites-available && -d /etc/nginx/sites-enabled ]] ||
        die "The host Nginx must use Ubuntu's sites-available/sites-enabled layout."
    validate_nginx_config
    if nginx -T 2>/dev/null | awk -v domain="$FQDN" '
        $1=="server_name" { for (i=2;i<=NF;i++) { gsub(/;$/, "", $i); if (tolower($i)==domain) found=1 } }
        END { exit !found }'; then
        die "Nginx already contains this server name."
    fi
    if [[ $TLS_MODE == 1 ]]; then verify_cert; fi
    if [[ -n $OIDC_CA ]]; then
        openssl x509 -in "$OIDC_CA" -noout >/dev/null || die "Invalid OIDC CA PEM."
        if grep -q 'PRIVATE KEY-----' "$OIDC_CA"; then die "OIDC CA file must not contain a private key."; fi
    fi
    if [[ -n $PVE_CA ]]; then
        openssl x509 -in "$PVE_CA" -noout >/dev/null || die "Invalid Proxmox CA certificate."
        if grep -q -- 'PRIVATE KEY-----' "$PVE_CA"; then die "Proxmox CA file must not contain a private key."; fi
    fi

    STEP="clone and configure application"
    log "Cloning repository and generating private configuration"
    git clone --single-branch --branch main "$REPO" "$APP_DIR"
    chmod 0700 "$APP_DIR"
    [[ -f $APP_DIR/compose.yaml && -f $APP_DIR/.env.example && ! -e $APP_DIR/.env && ! -L $APP_DIR/.env ]] ||
        die "Unexpected repository layout."
    install -d -m 0755 "$APP_DIR/certs"
    if [[ -n $PVE_CA ]]; then install -m 0644 "$PVE_CA" "$APP_DIR/certs/pve-root-ca.pem"; fi
    if [[ -n $OIDC_CA ]]; then
        # requests/Authlib need the system roots as well as the private SSO CA.
        { cat /etc/ssl/certs/ca-certificates.crt; printf '\n'; cat "$OIDC_CA"; } > "$APP_DIR/certs/oidc-ca-bundle.pem"
        chmod 0644 "$APP_DIR/certs/oidc-ca-bundle.pem"
    fi
    DJANGO_KEY=$(openssl rand -hex 32)
    DB_PASSWORD=$(openssl rand -hex 32)
    (set -o noclobber; write_env > "$APP_DIR/.env")
    chmod 0600 "$APP_DIR/.env"
    unset DJANGO_KEY DB_PASSWORD OIDC_CLIENT_SECRET PVE_TOKEN_SECRET

    STEP="build and preflight external integrations"
    log "Building web image and checking OIDC + read-only Proxmox API"
    compose config --quiet
    compose build web
    preflight_integrations

    STEP="start PostgreSQL and application"
    log "Starting database and application; waiting for migrations and health"
    compose up -d --wait --wait-timeout 240
    health_check "http://127.0.0.1:$WEB_PORT/health/"

    if [[ $TLS_MODE == 2 ]]; then
        STEP="obtain Let's Encrypt certificate"
        log "Requesting certificate through HTTP-01 (DNS and TCP 80 must reach this host)"
        install -d -m 0755 "$WEBROOT"
        (set -o noclobber; render_http challenge > "$SITE")
        SITE_CREATED=1
        chmod 0644 "$SITE"
        enable_site
        certbot certonly --webroot -w "$WEBROOT" --cert-name "$FQDN" -d "$FQDN" \
            --non-interactive --agree-tos --email "$ACME_EMAIL"
        verify_cert
    fi
    STEP="configure and test HTTPS"
    log "Configuring Nginx HTTPS reverse proxy"
    if [[ $SITE_CREATED == 1 ]]; then
        render_site > "$SITE"
    else
        (set -o noclobber; render_site > "$SITE")
        SITE_CREATED=1
    fi
    chmod 0644 "$SITE"
    enable_site
    local -a ca_args=()
    if [[ -n $WEB_CA ]]; then ca_args=(--cacert "$WEB_CA"); fi
    health_check --resolve "$FQDN:443:127.0.0.1" "${ca_args[@]}" "https://$FQDN/health/"
    if [[ $TLS_MODE == 2 ]]; then
        STEP="configure certificate renewal"
        setup_renewal
    fi
    SUCCESS=1
    log "Installation completed"
    printf 'Open: https://%s/\nOIDC redirect: https://%s/auth/callback/\n' "$FQDN" "$FQDN"
    printf 'App directory: %s (root-only)\nDatabase volume: %s_postgres_data\n' "$APP_DIR" "$PROJECT"
    printf 'Status (root shell): cd %s && docker compose -p %s ps\n' "$APP_DIR" "$PROJECT"
    printf 'Next: verify login for an admin/teacher, class permissions, VMID availability and backup.\n'
    printf 'Health checks do not prove OIDC client authentication or complete Proxmox ACL visibility.\n'
}
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
