#!/usr/bin/env bash
# Approved root operator only. Uses a separate domain lineage and existing account.
set -euo pipefail
umask 077
[[ $EUID == 0 && $# == 1 ]] || exit 2
mode=$1
case "$mode" in issue|renew|check) ;; *) exit 2;; esac
base=/etc/youtopia-acme
for path in "$base" "$base/domain" "$base/domain/domain" "$base/domain/account" "$base/certbot-image.txt"; do
  [[ -e "$path" && ! -L "$path" && $(stat -c %u "$path") == 0 ]] || exit 1
  [[ $(stat -c %a "$path") == 700 || $(stat -c %a "$path") == 600 ]] || exit 1
done
read -r domain < "$base/domain/domain"
read -r account < "$base/domain/account"
[[ "$account" =~ ^[0-9a-f]{32}$ ]] || exit 1
python3 - "$domain" <<'PY'
import ipaddress,re,sys
value=sys.argv[1]
assert value.isascii() and value==value.lower() and 3<=len(value)<=253
labels=value.split('.')
assert len(labels)>=2 and not labels[-1].isdigit()
assert all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',p) for p in labels)
try: ipaddress.ip_address(value)
except ValueError: pass
else: raise SystemExit('DOMAIN_NOT_IP_REQUIRED')
PY
certificate=/etc/letsencrypt/live/youtopia-domain/cert.pem
if [[ "$mode" == check ]]; then
  openssl x509 -in "$certificate" -noout -checkhost "$domain"
  openssl x509 -in "$certificate" -noout -checkend 172800
  exit
fi
read -r image < "$base/certbot-image.txt"
[[ "$image" =~ ^certbot/certbot:v5\.9\.0@sha256:[0-9a-f]{64}$ ]] || exit 1
[[ $(uname -m) == x86_64 ]] || exit 1
docker --host=unix:///var/run/docker.sock image inspect "$image" >/dev/null
config=/etc/letsencrypt
work=/var/lib/youtopia-acme-client
logs=/var/log/youtopia-acme
for path in "$config" "$work" "$logs" /var/lib/youtopia-acme; do
  [[ -d "$path" && ! -L "$path" && $(stat -c %u "$path") == 0 ]] || exit 1
done
options=(run --rm --pull=never --read-only --cap-drop ALL --security-opt no-new-privileges:true
  --memory 512m --memory-swap 512m --cpus 0.5 --pids-limit 128 --tmpfs /tmp:rw,noexec,nosuid,size=32m
  --mount "type=bind,src=$config,dst=/etc/letsencrypt"
  --mount "type=bind,src=$work,dst=/var/lib/letsencrypt"
  --mount "type=bind,src=$logs,dst=/var/log/letsencrypt"
  --mount type=bind,src=/var/lib/youtopia-acme,dst=/webroot)
before=$(sha256sum "$certificate" 2>/dev/null | cut -d' ' -f1 || true)
if [[ "$mode" == renew ]]; then
  docker --host=unix:///var/run/docker.sock "${options[@]}" "$image" renew \
    --cert-name youtopia-domain --account "$account" --non-interactive
else
  [[ ! -e "$config/renewal/youtopia-domain.conf" && ! -L "$config/renewal/youtopia-domain.conf"
     && ! -e "$config/live/youtopia-domain" && ! -L "$config/live/youtopia-domain" ]] || exit 1
  docker --host=unix:///var/run/docker.sock "${options[@]}" "$image" certonly \
    --non-interactive --agree-tos --account "$account" --cert-name youtopia-domain \
    --webroot --webroot-path /webroot -d "$domain"
fi
openssl x509 -in "$certificate" -noout -checkhost "$domain"
openssl x509 -in "$certificate" -noout -checkend 172800
after=$(sha256sum "$certificate" | cut -d' ' -f1)
if [[ "$mode" == renew && "$before" != "$after" ]]; then
  if systemctl is-active --quiet nginx.service; then
    nginx -t
    systemctl reload nginx.service
  else
    echo 'DOMAIN_CERTIFICATE_RENEWED; nginx inactive, no start performed'
  fi
fi
