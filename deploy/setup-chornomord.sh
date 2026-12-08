#!/bin/bash
# Одноразове підключення власного домену: expenses.chornomord.com і api.expenses.chornomord.com.
# Перед запуском у Cloudflare мають бути A-записи на 136.114.43.127 з Proxy status = DNS only.
#   bash /opt/expenses-api/deploy/setup-chornomord.sh
set -euo pipefail
SERVER_IP=136.114.43.127
SITE=expenses.chornomord.com
API=api.expenses.chornomord.com
Y=$'\e[1;33m'; G=$'\e[1;32m'; R=$'\e[1;31m'; N=$'\e[0m'
step() { echo; echo "${Y}=== $* ===${N}"; }

step "1. DNS"
for d in $SITE $API; do
  ip=$(getent ahostsv4 "$d" | awk 'NR==1{print $1}')
  echo "$d -> ${ip:-нічого}"
  if [ "$ip" != "$SERVER_IP" ]; then
    echo "${R}$d ще не вказує на $SERVER_IP.${N} Перевір A-запис у Cloudflare і вимкни проксі (сіра хмарка, DNS only)."
    exit 1
  fi
done

step "2. Сертифікат Let's Encrypt"
if [ -d /etc/letsencrypt/live/$SITE ]; then
  echo "уже є"
else
  sudo systemctl stop nginx
  if ! sudo certbot certonly --standalone --cert-name $SITE -d $SITE -d $API \
       --agree-tos --register-unsafely-without-email --non-interactive; then
    sudo systemctl start nginx; exit 1
  fi
  sudo systemctl start nginx
fi
sudo certbot certificates --cert-name $SITE 2>/dev/null | grep -E "Domains|Expiry"

step "3. Nginx"
sudo cp /opt/expenses-api/deploy/nginx-chornomord.conf /etc/nginx/sites-available/$SITE.conf
sudo ln -sf /etc/nginx/sites-available/$SITE.conf /etc/nginx/sites-enabled/
sudo nginx -t && sudo systemctl reload nginx
sleep 2

step "4. Перевірка"
curl -s https://$API/version; echo
curl -s -o /dev/null -w "https://$SITE -> %{http_code}\n" https://$SITE/
curl -s -o /dev/null -w "http://$API -> %{http_code} (очікується 301)\n" http://$API/
echo "${G}Готово.${N} Відкрий https://$SITE"
