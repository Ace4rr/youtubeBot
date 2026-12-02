# FilmBot

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Docker Compose](https://img.shields.io/badge/Docker%20Compose-Ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)](docker-compose.yml)
[![Telegram Mini App](https://img.shields.io/badge/Telegram-Mini%20App-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)](https://core.telegram.org/bots/webapps)

_Лёгкий Telegram-бот и Mini App-лента для совместного списка YouTube-видео._

Возможности:
* Добавление роликов по любой ссылке YouTube (`youtube.com`, `youtu.be`, `shorts`, `live`) с заметкой в том же сообщении.
* Повторная отправка ссылки на видео из **Архива** автоматически возвращает его обратно в основную ленту.
* **Telegram Mini App (`/feed`)**: YouTube-лента в стиле Antigravity (Catppuccin Macchiato) с HD-обложками, поиском, сортировкой, фильтрами, рулеткой, лайками и архивом.
* Карточный режим (`/list`) с фото-каруселью и автономная выгрузка в HTML (`/html`).
* Автоматический HTTPS через sidecar-контейнер `cloudflared` (не требует домена и открытых портов).
* Строгий доступ по списку Telegram `user_id` и проверка подписи `initData` (HMAC-SHA256).
* Хранение базы в локальном SQLite (`./data/filmbot.db`).

---

## Установка

### Рекомендуемый способ: `.env` + Docker Compose

1. Создайте бота у [@BotFather](https://t.me/BotFather) и скопируйте `BOT_TOKEN`.
2. Узнайте Telegram `user_id` всех участников через [@userinfobot](https://t.me/userinfobot).
3. Скопируйте шаблон переменных и заполните его:
   ```bash
   cp .env.example .env
   ```
   ```env
   BOT_TOKEN=1234567890:ABCdefGHIjklMNOpqrsTUVwxyz
   ALLOWED_USER_IDS=123456789,987654321
   USER_LABELS=123456789:Аня,987654321:Макс
   NOTIFY_MODE=none
   WEBAPP_URL=
   WEBAPP_PORT=8080
   TZ=Europe/Moscow
   ```
4. Запустите контейнеры:
   ```bash
   docker compose up -d --build
   ```
5. Откройте бота в Telegram и отправьте `/start` с каждого разрешённого аккаунта.

### Альтернативные варианты
<details>
<summary>Альтернативы: креды прямо в docker-compose.yml / Свой домен без cloudflared</summary>

#### 1. Указать креды прямо в `docker-compose.yml` (без `.env`)
Обязательно берите значения с запятыми, двоеточиями и спецсимволами (`<3`) в кавычки:

```yaml
services:
  filmbot:
    build: .
    container_name: filmbot
    restart: unless-stopped
    environment:
      BOT_TOKEN: "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
      ALLOWED_USER_IDS: "123456789,987654321"
      USER_LABELS: "123456789:Аня,987654321:Макс"
      NOTIFY_MODE: "none"
      WEBAPP_URL: ""
      WEBAPP_PORT: "8080"
      TZ: "Europe/Moscow"
    volumes:
      - ./data:/app/data
    mem_limit: 128m
```

> Не коммитьте `docker-compose.yml` с реальным `BOT_TOKEN` в публичный репозиторий.

#### 2. Свой домен вместо `cloudflared` (Ubuntu Server)
Telegram Mini App требует валидный HTTPS. Проксируйте `443` порт через Caddy или Nginx на `127.0.0.1:8080`:
1. В `docker-compose.yml` добавьте `ports: ["127.0.0.1:8080:8080"]` сервису `filmbot` и удалите сервис `cloudflared`.
2. В `.env` задайте `WEBAPP_URL=https://your-domain.example`.
3. Настройте `ufw` (порт `8080` наружу не открывается):
   ```bash
   sudo ufw allow OpenSSH
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   sudo ufw default deny incoming
   sudo ufw enable
   ```

</details>

---

## Переменные окружения

| Переменная | Обязательно | По умолчанию | Допустимые значения / пример | Описание |
|---|---|---|---|---|
| `BOT_TOKEN` | Да | — | `1234567890:AA...` | Токен бота от `@BotFather` |
| `ALLOWED_USER_IDS` | Да | — | `123456789,987654321` | Разрешённые Telegram `user_id` через запятую (остальные игнорируются) |
| `USER_LABELS` | Нет | Имя из Telegram | `123456789:Аня,987654321:Макс` | Отображаемые имена в карточках (`id:Имя` через запятую, до 32 символов) |
| `NOTIFY_MODE` | Нет | `none` | `none` \| `add` | `none` — тихий режим без пушей; `add` — уведомлять остальных только при добавлении новой ссылки |
| `WEBAPP_URL` | Нет | Пусто (авто) | `https://film.example.com` | Постоянный HTTPS URL для Mini App; если пусто, используется туннель `cloudflared` |
| `WEBAPP_PORT` | Нет | `8080` | `8080` | Внутренний HTTP-порт сервера Mini App |
| `TZ` | Нет | `Europe/Moscow` | `Europe/Moscow`, `UTC` | Часовой пояс контейнера |

---

## Команды и вкладки ленты

| Команда | Описание |
|---|---|
| `/start`, `/help` | Приветствие и быстрые кнопки |
| `/feed` (алиас `/grid`) | Открыть Mini App ленту |
| `/list` | Листать по одной карточке в чате |
| `/matches` | Открыть сразу вкладку мэтчей |
| `/random [минуты]` | Рулетка (приоритет у мэтчей; пример `/random 20`) |
| `/find <текст>` | Поиск по названию, каналу и заметке |
| `/html` | Скачать автономный файл `filmbot-feed.html` |
| `/stats` | Количество видео, мэтчей и суммарное время |

| Вкладка | Что показывает |
|---|---|
| `Все` | Непросмотренные видео (сначала мэтчи, затем новые) |
| `♥ Мэтчи` | Непросмотренные видео, где поставили лайк 2+ участника |
| `◷ <20м` | Непросмотренные ролики короче 20 минут |
| `◴ 20+м` | Непросмотренные ролики длиннее 20 минут |
| `Архив` | Просмотренные видео (повторная отправка ссылки вернёт видео в `Все`) |

---

## Обновление и диагностика

* **Обновить код без потери базы (`./data/filmbot.db`):**
  ```bash
  git pull
  docker compose up -d --build
  ```
* **Посмотреть логи бота и URL туннеля:**
  ```bash
  docker compose logs -f
  ```
* **Запустить локальные тесты:**
  ```bash
  python -m unittest discover -s tests -v
  ```
