#!/usr/bin/env bash
# Self-hosted Keycloak for UCNCloud VMID; Ubuntu 26.04 LTS.
# Copyright (c) 2026 Ib Helmer Nielsen. Apache-2.0.
set -Eeuo pipefail
set +x
umask 077
KC_REPO_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# Reuse safe prompts, Docker and Nginx helpers. Do not execute their mains.
source "$KC_REPO_DIR/deploy/add-nginx-app.sh"

APP_DIR=/opt/ucncloud-keycloak
PROJECT=ucncloud-keycloak
SITE=/etc/nginx/sites-available/ucncloud-keycloak.conf
LINK=/etc/nginx/sites-enabled/ucncloud-keycloak.conf
WEBROOT=/var/lib/ucncloud-keycloak/acme

kc_usage() {
    cat <<'HELP'
UCNCloud — interactive Keycloak installer, Ubuntu 26.04 LTS
Usage: sudo bash install-keycloak.sh
       bash install-keycloak.sh --help

Run from the full, reviewed VMID Git repository. New installation only.
Deploys Keycloak 26.8.4 in production mode, PostgreSQL 17 and shared Nginx.
Creates a realm, confidential VMID client (PKCE), groups, permanent Keycloak
administrator and a first VMID administrator with a temporary password.
No Entra ID dependency. DNS/firewall must be configured separately.
Run VMID install.sh afterwards and select provider 3 (local Keycloak).
HELP
}
valid_slug() { [[ $1 =~ ^[a-z][a-z0-9._-]{1,63}$ ]]; }
valid_realm() { valid_slug "$1" && [[ $1 != master ]]; }
valid_admin_cidr() {
    python3 - "$1" <<'PY' >/dev/null 2>&1
import ipaddress, sys
n = ipaddress.ip_network(sys.argv[1], strict=True)
sys.exit(0 if n.version == 4 and n.prefixlen >= 1 and str(n) == sys.argv[1] else 1)
PY
}
kc_proxy_headers() {
    cat <<EOF
        proxy_pass http://127.0.0.1:$WEB_PORT;
        proxy_http_version 1.1;
        proxy_set_header Host $FQDN;
        proxy_set_header X-Forwarded-Host $FQDN;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header Forwarded "";
        proxy_set_header X-Forwarded-Prefix "";
        proxy_read_timeout 120s;
        proxy_buffer_size 16k;
        proxy_buffers 8 16k;
EOF
}
kc_admin_location() {
    local pattern=$1
    printf '    location %s {\n' "$pattern"
    printf '        allow 127.0.0.1;\n        allow %s;\n        deny all;\n' "$ADMIN_CIDR"
    kc_proxy_headers
    printf '    }\n'
}
kc_public_location() {
    printf '    location %s {\n' "$1"
    kc_proxy_headers
    printf '    }\n'
}
render_kc_site() {
    render_http final
    cat <<EOF
server {
    listen 443 ssl;
    server_name $FQDN;
    ssl_certificate $TLS_CERT;
    ssl_certificate_key $TLS_KEY;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 1m;
    # Avoid logging authorization-code query strings in the access log.
    access_log off;
    location = / { return 302 https://$FQDN/admin/; }
EOF
    # Admin console/API and master-realm endpoints restricted by peer IP.
    kc_admin_location '= /admin'
    kc_admin_location '^~ /admin/'
    kc_admin_location '= /realms/master'
    kc_admin_location '^~ /realms/master/'
    # Allow public realm OIDC, web assets and standards discovery. Do not proxy
    # the management port or other internal paths.
    kc_public_location '^~ /realms/'
    kc_public_location '^~ /resources/'
    kc_public_location '^~ /.well-known/'
    printf '    location / { return 404; }\n}\n'
}
kc_boot() {
    env -i PATH="$PATH" HOME=/root docker --host unix:///var/run/docker.sock compose \
        --project-name "$PROJECT" --project-directory "$APP_DIR" \
        --env-file "$APP_DIR/.env" --env-file "$APP_DIR/bootstrap.env" \
        -f "$APP_DIR/compose.yaml" -f "$APP_DIR/compose.bootstrap.yaml" "$@"
}
kc_local_discovery() {
    curl --noproxy '*' --fail --silent --show-error --max-time 8 \
        -H "Host: $FQDN" -H "X-Forwarded-Host: $FQDN" -H 'X-Forwarded-Proto: https' \
        -H 'X-Forwarded-Port: 443' -H 'X-Forwarded-For: 127.0.0.1' \
        "http://127.0.0.1:$WEB_PORT/realms/$1/.well-known/openid-configuration"
}
verify_discovery() {
    python3 -c 'import json,sys; m=json.load(sys.stdin); issuer=sys.argv[1]; sys.exit(0 if m.get("issuer")==issuer and str(m.get("authorization_endpoint","")).startswith(issuer+"/") and str(m.get("token_endpoint","")).startswith(issuer+"/") else 1)' "$1"
}
wait_kc() {
    local realm=$1 deadline=$((SECONDS+300))
    until kc_local_discovery "$realm" 2>/dev/null | verify_discovery "https://$FQDN/realms/$realm" 2>/dev/null; do
        (( SECONDS < deadline )) || die "Keycloak discovery did not become ready; check Compose logs."
        sleep 5
    done
    printf 'Keycloak discovery ready: realm %s.\n' "$realm"
}
write_kc_input() {
    # Secrets supplied only in the short-lived root process environment, not argv.
    (
        export FQDN WEB_PORT VMID_FQDN REALM CLIENT_ID TEACHER_GROUP ADMIN_GROUP
        export BOOT_CLIENT BOOT_SECRET ADMIN_USERNAME ADMIN_PASSWORD ADMIN_EMAIL
        export VMID_ADMIN_USERNAME VMID_ADMIN_PASSWORD VMID_ADMIN_EMAIL OIDC_CA_FILE
        python3 - <<'PY'
import os,json
keys={"sso_fqdn":"FQDN","web_port":"WEB_PORT","vmid_fqdn":"VMID_FQDN",
      "realm":"REALM","client_id":"CLIENT_ID","teacher_group":"TEACHER_GROUP",
      "admin_group":"ADMIN_GROUP","bootstrap_client":"BOOT_CLIENT",
      "bootstrap_secret":"BOOT_SECRET","admin_username":"ADMIN_USERNAME",
      "admin_password":"ADMIN_PASSWORD","admin_email":"ADMIN_EMAIL",
      "vmid_admin_username":"VMID_ADMIN_USERNAME","vmid_admin_password":"VMID_ADMIN_PASSWORD",
      "vmid_admin_email":"VMID_ADMIN_EMAIL","oidc_ca_file":"OIDC_CA_FILE"}
print(json.dumps({key:os.environ[value] for key,value in keys.items()},indent=2))
PY
    )
}
kc_cleanup() {
    local status=$?
    if (( SUCCESS == 0 && status != 0 )); then
        printf '\nKeycloak setup stopped during: %s.\n' "$STEP" >&2
        if (( SITE_ENABLED == 1 )); then
            rm -f -- "$LINK"
            if nginx -t >/dev/null 2>&1; then systemctl reload nginx || true; fi
            printf 'Disabled only the new SSO site. Other sites were not edited.\n' >&2
        fi
        if [[ -d $APP_DIR ]]; then
            printf 'Preserved root-only files and PostgreSQL volume at project %s (%s).\n' "$PROJECT" "$APP_DIR" >&2
            printf 'Do not delete the data or rerun blindly. Review README recovery guidance.\n' >&2
        fi
    fi
}
kc_main() {
    if [[ ${1:-} == --help || ${1:-} == -h ]]; then kc_usage; return; fi
    (( $# == 0 )) || die "Unknown argument; use --help."
    [[ $EUID == 0 && -t 0 ]] || die "Run as root in an interactive terminal."
    source /etc/os-release
    [[ ${ID:-} == ubuntu && ${VERSION_ID:-} == 26.04 ]] || die "Targets Ubuntu 26.04 LTS."
    command -v python3 >/dev/null || die "Install Python 3 (sudo apt install python3) before running."
    exec 9>/run/ucncloud-vmid-install.lock
    flock -n 9 || die "Another UCNCloud installer/site setup is running."
    [[ ! -e $APP_DIR && ! -L $APP_DIR && ! -e $SITE && ! -L $SITE && ! -e $LINK && ! -L $LINK ]] ||
        die "Existing Keycloak deployment path/site found. Fresh installation only."
    trap kc_cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    STEP="collect configuration"
    log "Self-hosted Keycloak for UCNCloud"
    ask FQDN "Keycloak DNS name (FQDN)" "" valid_fqdn
    FQDN=${FQDN,,}
    ask WEB_PORT "Keycloak local HTTP port" 8080 valid_port
    WEB_PORT=$((10#$WEB_PORT))
    ask VMID_FQDN "VMID public DNS name (distinct FQDN, exact callback)" "" valid_fqdn
    VMID_FQDN=${VMID_FQDN,,}
    [[ $FQDN != "$VMID_FQDN" ]] || die "Keycloak and VMID require distinct DNS names."
    ask REALM "Keycloak realm (not master)" ucncloud valid_realm
    CLIENT_ID=ucncloud-vmid
    TEACHER_GROUP=ucncloud-teachers
    ADMIN_GROUP=ucncloud-admins
    ask ADMIN_CIDR "Trusted IPv4 management CIDR seen by Nginx (e.g. 192.168.241.0/24)" 127.0.0.1/32 valid_admin_cidr
    printf 'Admin UI/API and master realm will be accessible only from 127.0.0.1 and %s.\n' "$ADMIN_CIDR"
    ask ADMIN_USERNAME "Permanent Keycloak master administrator username" kc-admin valid_slug
    ask ADMIN_EMAIL "Keycloak administrator email" "" valid_email
    ask VMID_ADMIN_USERNAME "Initial VMID application administrator username" vmid-admin valid_slug
    ask VMID_ADMIN_EMAIL "VMID administrator email" "$ADMIN_EMAIL" valid_email
    printf 'HTTPS: 1 = existing trusted certificate/key, 2 = Let\x27s Encrypt (public DNS, TCP 80/443).\n'
    ask TLS_MODE "HTTPS mode" 1 valid_choice_tls
    WEB_CA=""
    if [[ $TLS_MODE == 1 ]]; then
        ask TLS_CERT "Absolute path to full-chain certificate PEM" "" valid_path
        ask TLS_KEY "Absolute path to unencrypted private key PEM" "" valid_path
        if yesno "Is this a private CA? Supply the public CA PEM for VMID and verification"; then
            ask WEB_CA "Absolute path to public CA PEM (no private key)" "" valid_path
        fi
    else
        ask ACME_EMAIL "Let's Encrypt account email" "" valid_email
        printf 'Terms: https://letsencrypt.org/repository/\n'
        yesno "Do you accept the Let's Encrypt subscriber agreement?" || die "Terms not accepted."
        TLS_CERT=/etc/letsencrypt/live/$FQDN/fullchain.pem
        TLS_KEY=/etc/letsencrypt/live/$FQDN/privkey.pem
        [[ ! -e /etc/letsencrypt/live/$FQDN && ! -e /etc/letsencrypt/renewal/$FQDN.conf ]] ||
            die "Existing certificate found; select existing certificate mode."
    fi
    printf '\nSSO: https://%s/realms/%s\nVMID callback: https://%s/auth/callback/\nLocal port: %s\n' "$FQDN" "$REALM" "$VMID_FQDN" "$WEB_PORT"
    printf 'Keycloak admin: %s; VMID admin: %s. Random passwords stored in a root-only file.\n' "$ADMIN_USERNAME" "$VMID_ADMIN_USERNAME"
    printf 'Separate PostgreSQL volume; shared Nginx, no changes to DNS, firewall or existing apps.\n'
    yesno "Proceed with Keycloak installation?" || { SUCCESS=1; log "Cancelled."; return; }

    STEP="install packages"
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends curl ca-certificates openssl iproute2 python3
    if ! command -v nginx >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends nginx
    fi
    if ! command -v docker >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends docker.io docker-compose-v2
    elif ! local_docker compose version >/dev/null 2>&1; then
        if dpkg-query -W -f='${Status}' docker.io 2>/dev/null | grep -q 'install ok installed'; then
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends docker-compose-v2
        else
            die "Install matching Docker Compose v2 plugin for your existing Docker first."
        fi
    fi
    if [[ $TLS_MODE == 2 ]] && ! command -v certbot >/dev/null; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends certbot
    fi
    systemctl enable --now docker
    local_docker info >/dev/null
    local_docker compose up --help | grep -- '--wait-timeout' >/dev/null || die "Compose v2 with --wait-timeout required."
    if [[ -n $(local_docker ps -aq --filter "label=com.docker.compose.project=$PROJECT") ]] ||
       [[ -n $(local_docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT") ]] ||
       [[ -n $(local_docker network ls -q --filter "label=com.docker.compose.project=$PROJECT") ]] ||
       local_docker volume inspect "${PROJECT}_postgres_data" >/dev/null 2>&1; then
        die "Existing Keycloak Docker resources found; protect the database."
    fi
    [[ -z $(ss -H -ltn "sport = :$WEB_PORT") ]] || die "Local port $WEB_PORT is in use."
    [[ -d /etc/nginx/sites-available && -d /etc/nginx/sites-enabled ]] || die "Ubuntu Nginx site layout required."
    validate_nginx_config
    check_site_collision
    if [[ $TLS_MODE == 1 ]]; then verify_cert; fi
    if [[ -n $WEB_CA ]]; then
        openssl x509 -in "$WEB_CA" -noout >/dev/null || die "Invalid CA PEM."
        if grep -q 'PRIVATE KEY-----' "$WEB_CA"; then die "CA file must not contain a private key."; fi
    fi

    STEP="generate Keycloak configuration"
    install -d -m 0700 "$APP_DIR"
    install -m 0600 "$KC_REPO_DIR/deploy/keycloak/compose.yaml" "$APP_DIR/compose.yaml"
    install -m 0600 "$KC_REPO_DIR/deploy/keycloak/compose.bootstrap.yaml" "$APP_DIR/compose.bootstrap.yaml"
    install -m 0700 "$KC_REPO_DIR/deploy/keycloak/provision.py" "$APP_DIR/provision.py"
    OIDC_CA_FILE=""
    if [[ -n $WEB_CA ]]; then
        install -d -m 0700 "$APP_DIR/certs"
        install -m 0600 "$WEB_CA" "$APP_DIR/certs/oidc-ca.pem"
        OIDC_CA_FILE="$APP_DIR/certs/oidc-ca.pem"
    fi
    KC_DB_PASSWORD=$(openssl rand -hex 32)
    BOOT_CLIENT=ucncloud-bootstrap-$(openssl rand -hex 8)
    BOOT_SECRET=$(openssl rand -hex 32)
    ADMIN_PASSWORD=$(openssl rand -hex 24)
    VMID_ADMIN_PASSWORD=$(openssl rand -hex 24)
    (set -o noclobber; {
        env_line KC_DB_PASSWORD "$KC_DB_PASSWORD"
        env_line KC_PUBLIC_BASE_URL "https://$FQDN"
        env_line KC_WEB_PORT "$WEB_PORT"
    } > "$APP_DIR/.env")
    (set -o noclobber; {
        env_line KC_BOOTSTRAP_ADMIN_CLIENT_ID "$BOOT_CLIENT"
        env_line KC_BOOTSTRAP_ADMIN_CLIENT_SECRET "$BOOT_SECRET"
    } > "$APP_DIR/bootstrap.env")
    (set -o noclobber; write_kc_input > "$APP_DIR/provision-input.json")
    unset KC_DB_PASSWORD BOOT_SECRET ADMIN_PASSWORD VMID_ADMIN_PASSWORD
    STEP="start PostgreSQL and obtain private bridge gateway"
    compose config --quiet
    compose up -d --wait --wait-timeout 180 db
    local gateway issuer
    gateway=$(local_docker network inspect "${PROJECT}_default" --format '{{range .IPAM.Config}}{{println .Gateway}}{{end}}' |
        python3 -c 'import ipaddress,sys; ips=[ipaddress.ip_address(s.strip()) for s in sys.stdin if s.strip()]; print(next(str(i) for i in ips if i.version==4))')
    [[ -n $gateway ]] || die "No IPv4 Docker gateway."
    # Only loopback and the dedicated project's bridge gateway may supply proxy headers.
    env_line KC_PROXY_TRUSTED_ADDRESSES "127.0.0.1,$gateway" >> "$APP_DIR/.env"

    STEP="start Keycloak in production mode"
    kc_boot config --quiet
    kc_boot up -d
    wait_kc master
    STEP="provision Keycloak realm, groups and VMID OIDC client"
    python3 "$APP_DIR/provision.py" "$APP_DIR"
    # Temporary bootstrap account has been deleted and credentials verified.
    # Recreate with base compose only; never keep bootstrap secrets in runtime.
    compose up -d --no-deps --force-recreate keycloak
    wait_kc "$REALM"
    rm -f -- "$APP_DIR/bootstrap.env" "$APP_DIR/provision-input.json"
    # The override template has no secrets; retain for documentation only.

    if [[ $TLS_MODE == 2 ]]; then
        STEP="obtain Let's Encrypt certificate"
        install -d -m 0755 "$WEBROOT"
        (set -o noclobber; render_http challenge > "$SITE")
        SITE_CREATED=1
        chmod 0644 "$SITE"
        enable_site
        certbot certonly --webroot -w "$WEBROOT" --cert-name "$FQDN" -d "$FQDN" \
            --non-interactive --agree-tos --email "$ACME_EMAIL"
        verify_cert
    fi
    STEP="configure shared Nginx HTTPS site"
    if [[ $SITE_CREATED == 1 ]]; then
        render_kc_site > "$SITE"
    else
        (set -o noclobber; render_kc_site > "$SITE")
        SITE_CREATED=1
    fi
    chmod 0644 "$SITE"
    enable_site

    STEP="verify exact OIDC discovery via HTTPS"
    local -a ca_args=()
    if [[ -n $WEB_CA ]]; then ca_args=(--cacert "$OIDC_CA_FILE"); fi
    issuer="https://$FQDN/realms/$REALM"
    curl --noproxy '*' --fail --silent --show-error --max-time 20 \
        --resolve "$FQDN:443:127.0.0.1" "${ca_args[@]}" "$issuer/.well-known/openid-configuration" |
        verify_discovery "$issuer"
    if [[ $TLS_MODE == 2 ]]; then setup_renewal; fi
    if ! curl --noproxy '*' --fail --silent --show-error --max-time 15 "${ca_args[@]}" \
        "$issuer/.well-known/openid-configuration" | verify_discovery "$issuer"; then
        printf 'WARNING: Local HTTPS is valid but normal DNS/routing test failed. Fix DNS before installing VMID.\n' >&2
    fi
    # Mark profile usable only after verified HTTPS, not during failed provisioning.
    (set -o noclobber; printf 'ready\n' > "$APP_DIR/ready")
    SUCCESS=1
    log "Keycloak installed and VMID client configured"
    printf 'Issuer: %s\nAdmin console: https://%s/admin/ (management CIDR: %s)\n' "$issuer" "$FQDN" "$ADMIN_CIDR"
    printf 'Read initial credentials securely: sudo cat %s/onboarding.json\n' "$APP_DIR"
    printf 'Install VMID next from the repository with sudo bash install.sh; choose provider 3 (local Keycloak).\n'
    printf 'Use the exact VMID hostname %s; credentials are not displayed or stored in Git.\n' "$VMID_FQDN"
    printf 'Test actual browser login, teacher/admin access and MFA; configure recovery/SMTP as appropriate.\n'
}
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then kc_main "$@"; fi
