# FilmBot

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Docker Compose](https://img.shields.io/badge/Docker%20Compose-Ready-2496ED?style=for-the-badge&logo=docker&logoColor=white)](docker-compose.yml)
[![Telegram Mini App](https://img.shields.io/badge/Telegram-Mini%20App-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)](https://core.telegram.org/bots/webapps)

_Tg бот с миниаппкой для пар для общего списка просмотра Youtube._

Возможности:
* Добавление роликов по любой ссылке YouTube (`youtube.com`, `youtu.be`, `shorts`, `live`) с заметкой в том же сообщении.
* Повторная отправка ссылки на видео из **Архива** автоматически возвращает его обратно в основную ленту.
* Tg MiniApp лента для удобства
* Карточный режим (`/list`) с фото-каруселью и автономная выгрузка в HTML (`/html`).
* Доступ по `user_id` и проверка подписи `initData` (HMAC-SHA256).
* Односторонняя отправка новых видео в Google Таблицу через Google Apps Script (опционально).

---

## Установка

### Рекомендуемый способ: `.env` + Docker Compose

1. Создайте бота у [@BotFather](https://t.me/BotFather) и скопируйте `BOT_TOKEN`.
2. Заполните .env:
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
---

## Переменные окружения

| Переменная | Обязательно | По умолчанию | Допустимые значения | Описание |
|---|---|---|---|---|
| `BOT_TOKEN` | Да | — | `1234567890:AA...` | Токен бота от `@BotFather` |
| `ALLOWED_USER_IDS` | Да | — | `123456789,987654321` | Разрешённые Telegram `user_id` через запятую (остальные игнорируются) |
| `USER_LABELS` | Нет | Имя из Telegram | `123456789:Аня,987654321:Макс` | Отображаемые имена в карточках (`id:Имя` через запятую, до 32 символов) |
| `NOTIFY_MODE` | Нет | `none` | `none` \| `add` | `none` — тихий режим без пушей; `add` — уведомлять остальных только при добавлении новой ссылки |
| `WEBAPP_URL` | Нет | Пусто (авто) | `https://film.example.com` | Постоянный HTTPS URL для Mini App; если пусто, используется туннель `cloudflared` |
| `WEBAPP_PORT` | Нет | `8080` | `8080` | Внутренний HTTP-порт сервера Mini App |
| `TZ` | Нет | `Europe/Moscow` | `Europe/Moscow`, `UTC` | Часовой пояс контейнера |
| `SHEETS_WEBHOOK_URL` | Нет | Пусто | `https://script.google.com/macros/s/.../exec` | URL веб-приложения Google Apps Script для добавления новых видео в таблицу |
| `SHEETS_WEBHOOK_SECRET` | Нет | Пусто | Строка | Секретный токен, совпадающий с `SECRET_TOKEN` в Apps Script |

---

## Интеграция с Google Таблицей (Apps Script)

1. Откройте таблицу → **Расширения → Apps Script**.
2. Вставьте код из [`scripts/google_apps_script.js`](scripts/google_apps_script.js) и задайте свой `SECRET_TOKEN`.
3. Нажмите **Развернуть → Новое развертывание → Веб-приложение** (выполнять от вашего имени, доступ: **Все**).
4. Укажите полученный URL в `SHEETS_WEBHOOK_URL` и токен в `SHEETS_WEBHOOK_SECRET` в `.env`.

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

