#!/usr/bin/env bash
# Non-destructive unit tests. No root, services or network required.
set -Eeuo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$script_dir/../install-keycloak.sh"
n=0
expect() { "$@" || { printf 'FAIL: %s\n' "$*" >&2; exit 1; }; n=$((n+1)); }
reject() { if ( "$@" ) >/dev/null 2>&1; then printf 'FAIL: expected rejection: %s\n' "$*" >&2; exit 1; fi; n=$((n+1)); }
expect valid_realm ucncloud
reject valid_realm master
reject valid_realm 'ucn/cloud'
expect valid_slug kc-admin
reject valid_slug 'user;bad'
expect valid_admin_cidr 192.168.241.0/24
expect valid_admin_cidr 127.0.0.1/32
reject valid_admin_cidr 0.0.0.0/0
reject valid_admin_cidr 192.168.241.5/24
reject valid_admin_cidr '192.168.1.0/24; include /bad'
reject valid_admin_cidr '2001:db8::/64'
expect valid_choice_provider 3
FQDN=sso.example.dk
WEB_PORT=8080
ADMIN_CIDR=192.168.241.0/24
TLS_MODE=1
TLS_CERT=/etc/ssl/certs/test.pem
TLS_KEY=/etc/ssl/private/test.pem
site=$(render_kc_site)
expect grep -Fq 'location ^~ /admin/' <<< "$site"
expect grep -Fq 'location ^~ /realms/master/' <<< "$site"
expect grep -Fq 'location ^~ /realms/' <<< "$site"
expect grep -Fq 'allow 192.168.241.0/24;' <<< "$site"
expect grep -Fq 'deny all;' <<< "$site"
expect grep -Fq 'proxy_pass http://127.0.0.1:8080;' <<< "$site"
expect grep -Fq 'proxy_set_header X-Forwarded-Proto https;' <<< "$site"
expect grep -Fq 'proxy_set_header X-Forwarded-For $remote_addr;' <<< "$site"
expect grep -Fq 'location / { return 404; }' <<< "$site"
reject grep -Fq '9000' <<< "$site"
TLS_MODE=2
WEBROOT=/var/lib/ucncloud-keycloak/acme
expect grep -Fq 'acme-challenge' <<< "$(render_kc_site)"
issuer=https://sso.example.dk/realms/ucncloud
discovery='{"issuer":"https://sso.example.dk/realms/ucncloud","authorization_endpoint":"https://sso.example.dk/realms/ucncloud/auth","token_endpoint":"https://sso.example.dk/realms/ucncloud/token"}'
expect verify_discovery "$issuer" <<< "$discovery"
reject verify_discovery 'https://other.example.dk/realms/ucncloud' <<< "$discovery"
reject verify_discovery "$issuer" <<< '{"issuer":"https://sso.example.dk/realms/ucncloud","authorization_endpoint":"https://bad.example","token_endpoint":"https://bad.example"}'
# Validate profile parsing without a real root-owned profile or any real secrets.
FQDN=vmid.example.dk
python3() { cat >/dev/null; printf '%s\n' "$issuer" ucncloud-vmid 'synthetic$#' 'openid profile email' groups ucncloud-teachers ucncloud-admins '' END; }
expect load_keycloak_profile /synthetic/profile.json >/dev/null
expect test "$OIDC_ISSUER" = "$issuer"
expect test "$OIDC_CLIENT_ID" = ucncloud-vmid
expect test "$OIDC_CLIENT_SECRET" = 'synthetic$#'
expect test "$OIDC_CA" = ''
unset -f python3
# Real reader safely refuses missing/untrusted profile.
reject load_keycloak_profile /nonexistent/profile.json
expect grep -Fq '127.0.0.1:${KC_WEB_PORT:-8080}:8080' "$KC_REPO_DIR/deploy/keycloak/compose.yaml"
expect grep -Fq 'command: ["start"]' "$KC_REPO_DIR/deploy/keycloak/compose.yaml"
reject grep -Fq 'KC_BOOTSTRAP_ADMIN_CLIENT_SECRET' "$KC_REPO_DIR/deploy/keycloak/compose.yaml"
printf 'PASS: %s Keycloak installer checks\n' "$n"
