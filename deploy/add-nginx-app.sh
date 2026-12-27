#!/usr/bin/env bash
# Add an HTTPS virtual host for an already running HTTP application.
# Copyright (c) 2026 Ib Helmer Nielsen. Licensed under Apache-2.0.
set -Eeuo pipefail
set +x
umask 077
SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
# Share the validated prompts and certificate/site functions with install.sh.
# shellcheck source=../install.sh
source "$SCRIPT_DIR/../install.sh"

usage_app() {
    cat <<'HELP'
Shared Nginx reverse proxy — add an application
Usage: sudo bash deploy/add-nginx-app.sh
       bash deploy/add-nginx-app.sh --help

Run from the VMID repository on the same host as Nginx.
The application must already serve HTTP on an exclusive 127.0.0.1 port.
Registers a new DNS-based HTTPS site; existing sites remain unchanged.
Supports trusted institutional certificates or Let's Encrypt HTTP-01.
Does not deploy the backend, change DNS/firewall or manage app login.
HELP
}
valid_body_mb() {
    [[ $1 =~ ^[0-9]{1,4}$ ]] && (( 10#$1 >= 1 && 10#$1 <= 1024 ))
}
valid_timeout() {
    [[ $1 =~ ^[0-9]{1,4}$ ]] && (( 10#$1 >= 10 && 10#$1 <= 3600 ))
}
# Unique per-site map for WebSocket Connection upgrades. No global
# nginx.conf modifications or shared map names.
make_map_name() {
    local sum
    sum=$(printf '%s' "$FQDN" | sha256sum)
    printf 'ucn_connection_%s' "${sum:0:16}"
}
render_app_site() {
    local connection_var
    connection_var=$(make_map_name)
    cat <<EOF
map \$http_upgrade \$$connection_var {
    default upgrade;
    '' close;
}
EOF
    render_http final
    cat <<EOF
server {
    listen 443 ssl;
    server_name $FQDN;
    ssl_certificate $TLS_CERT;
    ssl_certificate_key $TLS_KEY;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size ${BODY_MB}m;
    # Disable generic access logs to avoid logging OAuth query strings.
    # Configure site-specific, redacted request logging if required.
    access_log off;
    location / {
        proxy_pass http://127.0.0.1:$WEB_PORT;
        proxy_http_version 1.1;
        proxy_set_header Host $FQDN;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-Host $FQDN;
        proxy_set_header X-Forwarded-Port 443;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header Forwarded "";
        proxy_set_header X-Forwarded-Prefix "";
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection \$$connection_var;
        proxy_read_timeout ${READ_TIMEOUT}s;
    }
}
EOF
}
backend_check() {
    # Conservative guard: require an IPv4 loopback listener and do not accept
    # wildcard/non-local listeners. Docker deployments without a userland
    # listener must be checked and configured manually.
    local listeners
    listeners=$(ss -H -ltn "sport = :$WEB_PORT")
    if ! awk -v p="$WEB_PORT" '
        $4 == "127.0.0.1:" p { local4=1; next }
        $4 == "[::1]:" p { next }
        { nonlocal=1 }
        END { exit !(local4 && !nonlocal) }' <<< "$listeners"; then
        die "Backend must listen only on 127.0.0.1:$WEB_PORT (optional ::1); check ss and container ports."
    fi
    # Do not follow redirects or print response bodies.
    local status
    status=$(curl --noproxy '*' --silent --show-error --max-time 15 \
        --output /dev/null --write-out '%{http_code}' \
        -H "Host: $FQDN" -H 'X-Forwarded-Proto: https' "http://127.0.0.1:$WEB_PORT/")
    [[ $status =~ ^[234][0-9][0-9]$ ]] || die "Backend returned HTTP $status; fix the application first."
    printf 'Backend HTTP %s. Verify this is the intended application.\n' "$status"
}
check_site_collision() {
    local dump
    dump=$(nginx -T 2>/dev/null) || die "Cannot inspect Nginx configuration."
    # This precheck catches conventional declarations; validate_nginx_config
    # also rejects conflicting-server-name warnings after adding the file.
    if awk -v domain="$FQDN" -v upstream="http://127.0.0.1:$WEB_PORT" '
        $1=="server_name" { for (i=2;i<=NF;i++) { gsub(/;$/, "", $i); if (tolower($i)==domain) found=1 } }
        $1=="proxy_pass" { value=$2; gsub(/;$/, "", value); if (value==upstream || value==upstream "/") found=1 }
        END { exit !found }' <<< "$dump"; then
        die "Nginx already uses this server name or backend port."
    fi
}
app_cleanup() {
    local status=$?
    if (( SUCCESS == 0 && status != 0 )); then
        printf '\nSite setup stopped during: %s.\n' "$STEP" >&2
        if (( SITE_ENABLED == 1 )); then
            rm -f -- "$LINK"
            if nginx -t >/dev/null 2>&1; then systemctl reload nginx || true; fi
            printf 'Disabled only the new site. Other sites were not edited.\n' >&2
        fi
        if (( SITE_CREATED == 1 )); then
            printf 'New config retained at %s; review before enabling again.\n' "$SITE" >&2
        fi
        printf 'The backend, existing certificates and application data were not deleted.\n' >&2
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
add_app_main() {
    if [[ ${1:-} == --help || ${1:-} == -h ]]; then usage_app; return; fi
    (( $# == 0 )) || die "Unknown argument; use --help."
    [[ $EUID == 0 && -t 0 ]] || die "Run as root in an interactive terminal."
    source /etc/os-release
    [[ ${ID:-} == ubuntu && ${VERSION_ID:-} == 26.04 ]] || die "Targets Ubuntu 26.04 LTS."
    command -v nginx >/dev/null && [[ -d /etc/nginx/sites-available && -d /etc/nginx/sites-enabled ]] ||
        die "Host Nginx must already be installed with the Ubuntu site layout."
    for bin in curl openssl ss flock; do command -v "$bin" >/dev/null || die "Missing prerequisite: $bin"; done
    exec 9>/run/ucncloud-vmid-install.lock
    flock -n 9 || die "Another UCNCloud installation/site setup is running."
    trap app_cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    STEP="collect site configuration"
    log "Add an HTTPS virtual host to the shared Nginx proxy"
    ask FQDN "New application DNS name (FQDN)" "" valid_fqdn
    FQDN=${FQDN,,}
    ask WEB_PORT "Existing application loopback port" 8001 valid_port
    WEB_PORT=$((10#$WEB_PORT))
    ask BODY_MB "Maximum request body in MiB" 20 valid_body_mb
    BODY_MB=$((10#$BODY_MB))
    ask READ_TIMEOUT "Proxy read timeout in seconds" 120 valid_timeout
    READ_TIMEOUT=$((10#$READ_TIMEOUT))
    SITE=/etc/nginx/sites-available/app-$FQDN.conf
    LINK=/etc/nginx/sites-enabled/app-$FQDN.conf
    WEBROOT=/var/lib/ucncloud-nginx/acme/$FQDN
    [[ ! -e $SITE && ! -L $SITE && ! -e $LINK && ! -L $LINK ]] || die "Site file/link already exists."
    validate_nginx_config
    check_site_collision
    backend_check
    printf 'HTTPS: 1 = existing trusted certificate/key, 2 = Let\x27s Encrypt (public DNS, TCP 80/443).\n'
    ask TLS_MODE "HTTPS mode" 1 valid_choice_tls
    WEB_CA=""
    if [[ $TLS_MODE == 1 ]]; then
        ask TLS_CERT "Absolute path to full-chain PEM" "" valid_path
        ask TLS_KEY "Absolute path to unencrypted private key PEM" "" valid_path
        if yesno "Use a private CA PEM for the final HTTPS test?"; then
            ask WEB_CA "Absolute path to trusted public CA PEM" "" valid_path
        fi
        verify_cert
    else
        ask ACME_EMAIL "Let's Encrypt account email" "" valid_email
        printf 'Terms: https://letsencrypt.org/repository/\n'
        yesno "Do you accept the Let's Encrypt subscriber agreement?" || die "Terms not accepted."
        TLS_CERT=/etc/letsencrypt/live/$FQDN/fullchain.pem
        TLS_KEY=/etc/letsencrypt/live/$FQDN/privkey.pem
        [[ ! -e /etc/letsencrypt/live/$FQDN && ! -e /etc/letsencrypt/renewal/$FQDN.conf ]] ||
            die "An existing certificate was found. Select existing certificate mode."
    fi
    printf '\nhttps://%s/ -> http://127.0.0.1:%s/\nNew site: %s\n' "$FQDN" "$WEB_PORT" "$SITE"
    yesno "Create this site and reload Nginx?" || { SUCCESS=1; log "Cancelled."; return; }
    if [[ $TLS_MODE == 2 ]]; then
        STEP="obtain Let's Encrypt certificate"
        if ! command -v certbot >/dev/null; then
            apt-get update
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends certbot
        fi
        install -d -m 0755 "$WEBROOT"
        (set -o noclobber; render_http challenge > "$SITE")
        SITE_CREATED=1
        chmod 0644 "$SITE"
        enable_site
        certbot certonly --webroot -w "$WEBROOT" --cert-name "$FQDN" -d "$FQDN" \
            --non-interactive --agree-tos --email "$ACME_EMAIL"
        verify_cert
    fi
    STEP="configure new virtual host"
    if [[ $SITE_CREATED == 1 ]]; then
        render_app_site > "$SITE"
    else
        (set -o noclobber; render_app_site > "$SITE")
        SITE_CREATED=1
    fi
    chmod 0644 "$SITE"
    enable_site
    STEP="test HTTPS routing"
    local status
    local -a ca_args=()
    if [[ -n $WEB_CA ]]; then ca_args=(--cacert "$WEB_CA"); fi
    status=$(curl --noproxy '*' --silent --show-error --max-time 20 \
        --resolve "$FQDN:443:127.0.0.1" "${ca_args[@]}" \
        --output /dev/null --write-out '%{http_code}' "https://$FQDN/")
    [[ $status =~ ^[234][0-9][0-9]$ ]] || die "HTTPS returned HTTP $status."
    if [[ $TLS_MODE == 2 ]]; then
        STEP="configure certificate renewal"
        setup_renewal
    fi
    SUCCESS=1
    printf '\nHTTPS site enabled (HTTP %s): https://%s/\n' "$status" "$FQDN"
    printf 'Test from a client and configure the application public URL, cookies, CSRF, trusted proxy and login.\n'
    printf 'HTTP status cannot prove correct application routing or OIDC login. Check existing sites too.\n'
}
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then add_app_main "$@"; fi
