# Развёртывание MeetingMind на сервере с доменом

Эта инструкция описывает рекомендуемый вариант для одного владельца:

```text
Интернет → HTTPS и пароль Caddy → 127.0.0.1:8000 → MeetingMind
                                             └→ Ollama на этом же сервере
```

MeetingMind версии 0.1 не имеет собственной авторизации. Публичный доступ без
Caddy Basic Auth, VPN или другого внешнего уровня защиты запрещён. В инструкции
ниже Caddy выдаёт и обновляет TLS-сертификат автоматически, а приложение,
PostgreSQL, Redis и Ollama не публикуются в интернет.

## 1. Требования

Рекомендуемая исходная конфигурация:

- Ubuntu Server 24.04 LTS x86_64;
- 12–16 vCPU, 32 ГБ RAM и от 250 ГБ NVMe;
- минимум для нечастого использования: 8 vCPU, 16 ГБ RAM и 100 ГБ свободного
  места, но обработка будет заметно медленнее;
- статический публичный IPv4; IPv6 — только если он действительно настроен;
- домен или поддомен, например `meet.example.com`;
- SSH-доступ к пользователю с `sudo`.

NVIDIA GPU не обязателен. В текущей версии распознавание и диаризация внутри
контейнера работают на CPU; совместимый GPU ускорит только Ollama. Выбор и
настройка GPU выполняются отдельно после определения оборудования сервера.

## 2. DNS и сетевые порты

В панели DNS создайте:

- запись `A`: `meet.example.com` → публичный IPv4 сервера;
- запись `AAAA` только при рабочем публичном IPv6.

На сервере должны быть доступны извне:

- `22/tcp` — SSH, желательно только с доверенных адресов;
- `80/tcp` — HTTP-проверка и перенаправление на HTTPS;
- `443/tcp` — HTTPS.

Порты `8000`, `5432`, `6379` и `11434` открывать в firewall или панели
провайдера нельзя. API уже публикуется Docker только на `127.0.0.1`.

Пример UFW перед его включением:

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose
```

Docker предупреждает, что опубликованные контейнерные порты могут обходить
правила UFW. Поэтому безопасность здесь обеспечивается не только firewall:
MeetingMind привязан к loopback, а PostgreSQL и Redis вообще не имеют
опубликованных портов. См. [официальное предупреждение Docker](https://docs.docker.com/engine/install/ubuntu/#firewall-limitations).

## 3. Установка Docker Engine

Используйте официальный репозиторий Docker, а не случайный install-скрипт:

```bash
sudo apt update
sudo apt install -y ca-certificates curl git openssl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
```

```bash
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker run --rm hello-world
```

Команды соответствуют [официальной инструкции Docker для Ubuntu](https://docs.docker.com/engine/install/ubuntu/).

Добавьте пользователя развёртывания в группу Docker и войдите по SSH заново:

```bash
sudo usermod -aG docker "$USER"
exit
```

После повторного входа:

```bash
docker version
docker compose version
```

Членство в группе `docker` фактически даёт административный доступ к серверу;
не добавляйте туда посторонних пользователей.

## 4. Получение кода через Git

Создайте каталог приложения:

```bash
sudo install -d -o "$USER" -g "$USER" /srv/meetingmind
```

Если репозиторий публичный:

```bash
git clone https://github.com/byMystick/MeetingMind.git /srv/meetingmind
cd /srv/meetingmind
```

Для приватного репозитория используйте отдельный read-only deploy key в
GitHub: **Repository → Settings → Deploy keys**. Не копируйте на сервер свой
личный SSH-ключ.

## 5. Настройка окружения

```bash
cd /srv/meetingmind
cp .env.server.example .env
openssl rand -hex 32
nano .env
```

Вставьте сгенерированную hex-строку в обе переменные:

```dotenv
MM_POSTGRES_PASSWORD=ОДНА_И_ТА_ЖЕ_HEX_СТРОКА
MM_DATABASE_URL=postgresql+psycopg://meetingmind:ОДНА_И_ТА_ЖЕ_HEX_СТРОКА@postgres:5432/meetingmind
```

Затем защитите файл:

```bash
chmod 600 .env
```

`COMPOSE_FILE` в шаблоне автоматически подключает
`docker-compose.server.yml`. Он добавляет автозапуск контейнеров и Linux-
маршрут `host.docker.internal:host-gateway`, необходимый worker для Ollama.

## 6. Установка Ollama на сервер

Установите Ollama по [официальной инструкции для Linux](https://docs.ollama.com/linux):

```bash
curl -fsSL https://ollama.com/install.sh | sh
sudo systemctl enable --now ollama
```

Чтобы worker из Docker мог обратиться к Ollama на хосте, создайте override:

```bash
sudo systemctl edit ollama
```

Добавьте:

```ini
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
```

Примените и загрузите модель:

```bash
sudo systemctl daemon-reload
sudo systemctl restart ollama
ollama pull qwen2.5-coder:7b
curl http://127.0.0.1:11434/api/tags
```

`11434/tcp` не добавляется в UFW. После запуска MeetingMind отдельно проверьте
доступ из worker:

```bash
docker compose exec worker curl -fsS http://host.docker.internal:11434/api/tags
```

Ответ содержит список локальных моделей; содержимое встреч при этой проверке
никуда не отправляется.

## 7. Первый запуск MeetingMind

```bash
cd /srv/meetingmind
docker compose config --quiet
docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```

Первый запуск скачивает закреплённые модели Whisper и диаризации. Не закрывайте
SSH-сессию, пока служебные контейнеры `model` и `diarization-model` не завершатся
с кодом 0, а `api` не станет healthy.

Если `ready` не отвечает:

```bash
docker compose logs --tail=100 api
docker compose logs --tail=100 worker
```

Логи не должны содержать текст встречи. Не публикуйте их без проверки.

## 8. Установка Caddy и HTTPS

Установите официальный пакет Caddy. Актуальные команды находятся в
[документации Caddy](https://caddyserver.com/docs/install#debian-ubuntu-raspbian):

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl gnupg
curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
  | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
  | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg
sudo chmod o+r /etc/apt/sources.list.d/caddy-stable.list
sudo apt update
sudo apt install -y caddy
```

Создайте пароль интерактивно; Caddy не принимает открытый пароль в конфигурации:

```bash
sudo caddy hash-password --algorithm argon2id
```

Скопируйте полученный hash. Создайте файл окружения Caddy:

```bash
sudo nano /etc/caddy/meetingmind.env
```

Содержимое, без угловых скобок:

```dotenv
MEETINGMIND_DOMAIN=meet.example.com
MEETINGMIND_USER=owner
MEETINGMIND_PASSWORD_HASH=<ARGON2ID_HASH>
MEETINGMIND_PORT=8000
```

```bash
sudo chown root:caddy /etc/caddy/meetingmind.env
sudo chmod 640 /etc/caddy/meetingmind.env
sudo install -d /etc/systemd/system/caddy.service.d
sudo nano /etc/systemd/system/caddy.service.d/meetingmind.conf
```

Содержимое override:

```ini
[Service]
EnvironmentFile=/etc/caddy/meetingmind.env
```

Установите Caddyfile из репозитория:

```bash
sudo cp /srv/meetingmind/deploy/Caddyfile.example /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl daemon-reload
sudo systemctl reload caddy
sudo systemctl status caddy --no-pager
```

Caddy автоматически запрашивает публичный TLS-сертификат, если DNS уже ведёт
на сервер, а порты 80 и 443 доступны. Это штатное поведение
[Automatic HTTPS](https://caddyserver.com/docs/quick-starts/reverse-proxy#https-from-client-to-proxy).

## 9. Проверка домена

С компьютера владельца:

```bash
curl -I https://meet.example.com
```

Без пароля ожидается `401 Unauthorized`. Затем откройте домен в браузере,
введите имя `owner` и созданный пароль. Проверьте:

1. загрузку короткой обезличенной записи;
2. автоматический переход к готовому аудио;
3. расшифровку, участников и протокол;
4. Markdown/JSON экспорт;
5. отсутствие публичного ответа на `http://SERVER_IP:8000` и
   `http://SERVER_IP:11434`.

Для диагностики сертификата:

```bash
sudo journalctl -u caddy --since "15 minutes ago" --no-pager
```

## 10. Перенос существующих встреч с Mac

Сначала создайте свежую копию на Mac:

```bash
cd "/Users/admin/Documents/для баловства/MeetingMind"
scripts/backup.sh backups
```

Передавайте каталог копии только через SSH/SCP на закрытый каталог сервера:

```bash
sudo install -d -m 700 -o "$USER" -g "$USER" /srv/meetingmind-backups
scp -r backups/YYYYMMDDTHHMMSSZ user@SERVER:/srv/meetingmind-backups/
```

На сервере восстановление полностью заменит текущие данные MeetingMind:

```bash
cd /srv/meetingmind
MM_RESTORE_CONFIRM=meetingmind-restore \
  scripts/restore.sh /srv/meetingmind-backups/YYYYMMDDTHHMMSSZ
curl http://127.0.0.1:8000/ready
```

Не выполняйте восстановление поверх рабочей базы без свежей резервной копии.

## 11. Обновление и резервные копии

Перед каждым обновлением:

```bash
cd /srv/meetingmind
scripts/backup.sh /srv/meetingmind-backups
git pull --ff-only
docker compose up -d --build
curl http://127.0.0.1:8000/ready
```

Периодически переносите резервные копии на другой зашифрованный носитель или
закрытый сервер. Копия на том же диске не защищает от потери сервера.

Проверка места и состояния:

```bash
df -h / /var/lib/docker /srv
docker system df
docker compose ps
```

Не запускайте `docker compose down -v`: флаг `-v` удалит рабочие volumes.

## 12. Что прислать мне перед реальным развёртыванием

Чтобы провести установку вместе, достаточно сообщить:

- домен или поддомен;
- IP и SSH-пользователя сервера;
- Ubuntu-версию, число vCPU, RAM, размер диска;
- наличие и модель GPU;
- публичный или приватный GitHub-репозиторий;
- нужно ли переносить три текущие встречи с Mac.

Пароли, приватный SSH-ключ и содержимое встреч присылать не нужно.
