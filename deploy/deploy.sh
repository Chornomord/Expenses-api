#!/bin/bash
# Перше встановлення та оновлення Expenses API на сервері.
#   перший раз:  curl -fsSL https://raw.githubusercontent.com/Chornomord/Expenses-api/main/deploy/deploy.sh | bash
#   оновлення:   bash /opt/expenses-api/deploy/deploy.sh
set -euo pipefail
REPO=https://github.com/Chornomord/Expenses-api.git
DIR=/opt/expenses-api
API=api.yan-chornomord.politechlinux.webuniverseua.com
G=$'\e[1;32m'; Y=$'\e[1;33m'; N=$'\e[0m'
step() { echo; echo "${Y}=== $* ===${N}"; }

step "1. Користувач і код"
id expenses &>/dev/null || sudo useradd --system --home "$DIR" --shell /usr/sbin/nologin expenses
if [ -d "$DIR/.git" ]; then
  before=$(sudo -u expenses git -C "$DIR" rev-parse HEAD)
  sudo -u expenses git -C "$DIR" pull --ff-only
  # Скрипт міг оновитися разом з кодом — перезапустити вже нову версію
  if [ "$before" != "$(sudo -u expenses git -C "$DIR" rev-parse HEAD)" ] && [ -z "${DEPLOY_REEXEC:-}" ]; then
    DEPLOY_REEXEC=1 exec bash "$DIR/deploy/deploy.sh"
  fi
else
  sudo git clone "$REPO" "$DIR" && sudo chown -R expenses:expenses "$DIR"
fi
sudo -u expenses git -C "$DIR" log --oneline -3

step "1b. Залежності і ключ шифрування"
python3 -c "import cryptography" 2>/dev/null || sudo apt-get install -y -q python3-cryptography
# Каталог доступний лише власнику (700), тож перевіряти треба через sudo, інакше
# перевірка завжди «не бачить» файл і ключ перестворюється (дані стають нечитабельні).
if ! sudo test -f /etc/expenses-api/secret.key; then
  sudo install -d -m 700 -o expenses -g expenses /etc/expenses-api
  sudo bash -c 'set -o noclobber; head -c 32 /dev/urandom > /etc/expenses-api/secret.key'
  sudo chown expenses:expenses /etc/expenses-api/secret.key && sudo chmod 600 /etc/expenses-api/secret.key
  echo "створено /etc/expenses-api/secret.key (ЗБЕРЕЖІТЬ КОПІЮ: без нього дані не розшифрувати)"
else
  echo "ключ шифрування вже є"
fi

step "2. Тести"
sudo -u expenses bash -c "cd $DIR && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -q 2>&1 | tail -3"

step "3. systemd"
sudo cp "$DIR/deploy/expenses-api.service" /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable expenses-api
sudo systemctl restart expenses-api
for i in $(seq 1 15); do
  state=$(systemctl is-active expenses-api || true)
  [ "$state" = "active" ] && break
  sleep 1
done
echo "$state"
if [ "$state" != "active" ]; then
  echo "Служба не запустилась. Останні рядки журналу:"
  sudo journalctl -u expenses-api -n 20 --no-pager
  exit 1
fi

step "4. Nginx"
sudo cp "$DIR/deploy/nginx-api.conf" /etc/nginx/sites-available/$API.conf
sudo ln -sf /etc/nginx/sites-available/$API.conf /etc/nginx/sites-enabled/
# власний домен — лише якщо для нього вже отримано сертифікат (deploy/setup-chornomord.sh)
if sudo test -d /etc/letsencrypt/live/expenses.chornomord.com; then  # live/ читає лише root
  sudo cp "$DIR/deploy/nginx-chornomord.conf" /etc/nginx/sites-available/expenses.chornomord.com.conf
  sudo ln -sf /etc/nginx/sites-available/expenses.chornomord.com.conf /etc/nginx/sites-enabled/
fi
sudo nginx -t && sudo systemctl reload nginx
sleep 2   # reload асинхронний: дати воркерам підхопити новий конфіг

step "5. Сайт"
sudo mkdir -p /var/www/html/expenses
sudo cp -r "$DIR/web/." /var/www/html/expenses/ 2>/dev/null || true

step "6. Перевірка"
curl -s https://$API/version; echo
curl -s -o /dev/null -w "без ключа: %{http_code}\n" https://$API/v1/expenses
echo "${G}Готово.${N} Ключ: sudo -u expenses bash -c 'cd $DIR && EXP_DB=/var/lib/expenses-api/expenses.db python3 manage.py create-key \"Ім'\''я\"'"
