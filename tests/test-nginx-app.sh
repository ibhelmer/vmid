#!/usr/bin/env bash
# Non-destructive unit tests of the shared reverse proxy helper.
set -Eeuo pipefail
script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$script_dir/../deploy/add-nginx-app.sh"
n=0
expect() {
    "$@" || { printf 'FAIL: expected success: %s\n' "$*" >&2; exit 1; }
    n=$((n+1))
}
in_subshell() ( "$@" )
reject() {
    if in_subshell "$@" >/dev/null 2>&1; then
        printf 'FAIL: expected rejection: %s\n' "$*" >&2
        exit 1
    fi
    n=$((n+1))
}
expect valid_body_mb 20
expect valid_body_mb 1024
reject valid_body_mb 0
reject valid_body_mb 1025
reject valid_body_mb '20m;'
expect valid_timeout 120
expect valid_timeout 3600
reject valid_timeout 9
reject valid_timeout 3601
FQDN=assess.example.dk
WEB_PORT=8001
BODY_MB=100
READ_TIMEOUT=300
TLS_MODE=1
TLS_CERT=/etc/ssl/certs/test.pem
TLS_KEY=/etc/ssl/private/test.pem
first_map=$(make_map_name)
config=$(render_app_site)
expect grep -Fq "map \$http_upgrade \$$first_map {" <<< "$config"
expect grep -Fq "proxy_set_header Connection \$$first_map;" <<< "$config"
expect grep -Fq 'proxy_pass http://127.0.0.1:8001;' <<< "$config"
expect grep -Fq 'proxy_set_header X-Forwarded-Proto https;' <<< "$config"
expect grep -Fq 'proxy_set_header Forwarded "";' <<< "$config"
expect grep -Fq 'proxy_set_header X-Forwarded-For $remote_addr;' <<< "$config"
expect grep -Fq 'client_max_body_size 100m;' <<< "$config"
expect grep -Fq 'proxy_read_timeout 300s;' <<< "$config"
expect grep -Fq 'access_log off;' <<< "$config"
reject grep -Fq 'acme-challenge' <<< "$config"
FQDN=lab.example.dk
WEB_PORT=8002
second_map=$(make_map_name)
expect test "$first_map" != "$second_map"
TLS_MODE=2
WEBROOT=/var/lib/ucncloud-nginx/acme/lab.example.dk
config2=$(render_app_site)
expect grep -Fq 'server_name lab.example.dk;' <<< "$config2"
expect grep -Fq 'proxy_pass http://127.0.0.1:8002;' <<< "$config2"
expect grep -Fq "$WEBROOT" <<< "$config2"
expect grep -Fq 'try_files $uri =404;' <<< "$config2"

# Simulate nginx -t/-T, ss and curl; no privileged commands or network.
MOCK_NGINX='nginx: configuration file /etc/nginx/nginx.conf test is successful'
nginx() { printf '%s\n' "$MOCK_NGINX"; }
expect validate_nginx_config >/dev/null
MOCK_NGINX='nginx: [warn] conflicting server name "lab.example.dk" on 0.0.0.0:443, ignored'
reject validate_nginx_config
MOCK_NGINX='nginx: [warn] conflicting server name "other.example.dk" on 0.0.0.0:443, ignored'
expect validate_nginx_config >/dev/null
SITE=/etc/nginx/sites-available/app-lab.example.dk.conf
LINK=/etc/nginx/sites-enabled/app-lab.example.dk.conf
MOCK_NGINX="# configuration file $LINK:"
expect assert_site_loaded
MOCK_NGINX='# configuration file /etc/nginx/nginx.conf:'
reject assert_site_loaded
MOCK_NGINX='    server_name assess.example.dk;
        proxy_pass http://127.0.0.1:8001;'
expect check_site_collision
MOCK_NGINX='    server_name lab.example.dk;'
reject check_site_collision
MOCK_NGINX='        proxy_pass http://127.0.0.1:8002;'
reject check_site_collision

MOCK_LISTEN='LISTEN 0 128 127.0.0.1:8002 0.0.0.0:*'
MOCK_HTTP=302
ss() { printf '%s\n' "$MOCK_LISTEN"; }
curl() { printf '%s' "$MOCK_HTTP"; }
expect backend_check >/dev/null
MOCK_HTTP=503
reject backend_check
MOCK_HTTP=200
MOCK_LISTEN='LISTEN 0 128 0.0.0.0:8002 0.0.0.0:*'
reject backend_check
MOCK_LISTEN=''
reject backend_check
printf 'PASS: %s shared-proxy checks\n' "$n"
