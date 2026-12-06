# Slouka backend

Python 3.14, FastAPI, PostgreSQL 17, Redis. Команды выполняются из `backend/`;
импорты начинаются с `src`.

## Сервисы

| Production | Адрес |
| --- | --- |
| API (базовый URL) | `https://api.slouka.csmmark.me/api/v1` |
| Swagger | [API Docs](https://api.slouka.csmmark.me/api/v1/docs) |
| OpenAPI | [openapi.json](https://api.slouka.csmmark.me/api/v1/openapi.json) |
| Веб-почта Roundcube | [webmail.slouka.csmmark.me](https://webmail.slouka.csmmark.me) |
| CI/CD | [GitHub Actions](https://github.com/SloukaApp/backend/actions) |
| Образы backend | [GitHub Packages](https://github.com/orgs/SloukaApp/packages/container/package/backend) |

| Локально | Адрес |
| --- | --- |
| Swagger | [localhost:8000/api/v1/docs](http://localhost:8000/api/v1/docs) |
| OpenAPI | [localhost:8000/api/v1/openapi.json](http://localhost:8000/api/v1/openapi.json) |
| Mailpit | [localhost:8025](http://localhost:8025) |
| pgAdmin | [localhost:5050](http://localhost:5050), порт меняется через `PGADMIN_PORT` |

## Локальный запуск

Нужны Docker Compose и uv. Создайте `.env` из [.env.template](.env.template),
задайте пароль БД и соответствующий `DB__DSN`, случайные `AUTH__JWT_SECRET`
и `AUTH__CONFIRMATION_SECRET`,
`PGADMIN_DEFAULT_EMAIL` и непустой `PGADMIN_DEFAULT_PASSWORD`.
`AUTH__CONFIRMATION_SECRET` должен содержать не менее 32 символов и совпадать
у API и воркера. Для генерации отдельного секрета используйте
`uv run python -c 'import secrets; print(secrets.token_urlsafe(32))'`.

```bash
uv sync
make config
make up
```

Make использует `docker-compose.yaml` и `docker-compose.override.yaml`:
собирает dev-образы, запускает PostgreSQL, Redis, Mailpit, pgAdmin, API с reload
и Taskiq-воркер. Migrator применяет `alembic upgrade head` перед запуском API и воркера.

`make stop` останавливает сервисы, `make down` удаляет контейнеры и сети,
сохраняя `var/`. Остальные команды: `make build`, `make logs`, `make ps`.

Порты доступны только через loopback. С хоста PostgreSQL — `localhost:5432`,
SMTP Mailpit — `localhost:1025`. В pgAdmin сервер БД — `database:5432`,
параметры входа — `DB__USER`, `DB__PASSWORD`, `DB__NAME` из `.env`.
Для URL-спецсимволов в пароле БД задайте `DB__CONTAINER_DSN` с percent-encoding.

При запуске API вне Docker **сначала обеспечьте доступ к Redis**: dev Compose
не публикует его порт. Используйте локальный Redis или дополнительный локальный
Compose override с портом `127.0.0.1:6379:6379`. Затем поднимите PostgreSQL/Mailpit,
примените миграции и запустите `uv run uvicorn src.main:create_app --factory
--no-proxy-headers --reload` и отдельный процесс
`uv run taskiq worker src.worker.bootstrap:broker --workers 1 --max-async-tasks 4`.
DSN в `.env` должны указывать на доступные с хоста адреса. SMTP настраивается для воркера.

Регистрация и повторная отправка возвращают успех после записи задачи в Redis.
AuthService вычисляет код из ID подтверждения и `AUTH__CONFIRMATION_SECRET`.
Воркер передаёт код в MailService вне транзакции. При повторной выдаче задачи
после сбоя воркер воспроизводит тот же код, пока подтверждение действует.
При ошибке публикации API возвращает `503`, а аккаунт и запись подтверждения
остаются в БД. Новый код можно запросить через resend после cooldown.

Сброс пароля использует тот же воркер. `POST /api/v1/auth/password-reset/request`
принимает `email` и возвращает нейтральный `202`. Код приходит на подтверждённый
адрес, действует 15 минут по умолчанию и может быть запрошен заново через минуту.
`POST /api/v1/auth/password-reset/confirm` принимает `email`, `code` и `new_password`.
После `204` нужно войти с новым паролем. Refresh-токены всех устройств отзываются.

## Проверки

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src
uv run pytest
```

PR в `main` запускает эти проверки. Если push или PR меняет только Markdown-файлы,
пайплайн пропускается. Ручной запуск остаётся доступен.

Для локальной проверки лимитера с тем же образом Redis, что в CI и production:

```bash
docker run --rm -d --name slouka-test-redis -p 127.0.0.1:56379:6379 redis:7.4.9-bookworm
docker exec slouka-test-redis redis-cli ping
TEST_REDIS_DSN=redis://127.0.0.1:56379/0 make test
docker stop slouka-test-redis
```

Запускайте тесты после ответа `PONG`. Локально без `TEST_REDIS_DSN` проверки
с настоящим Redis пропускаются. В CI отсутствие DSN приводит к падению тестов.
Если DSN задан, недоступный Redis приводит к падению и локально, и в CI.

## Production и деплой

На VPS используются `docker-compose.yaml` и `docker-compose.prod.yaml`,
каталог `/opt/slouka`, Compose-проект `slouka`. Окружение — `production.env`
по [.env.prod.template](.env.prod.template), права `0600`. Dev override и Make не используются.

Push в `main` с изменениями помимо Markdown или ручной запуск workflow на `main` выполняет:

1. Проверки, сборку target `prod` и публикацию образа в GHCR с тегом SHA коммита.
2. SSH-вход по паролю и скачивание образа по digest с временным `GITHUB_TOKEN`.
3. Миграции из того же образа, обновление backend и Taskiq-воркера, ожидание запуска.
4. Проверку HTTPS OpenAPI. При ошибке job завершается неуспешно; автоматического отката нет.

Временные данные входа в GHCR удаляются после job. Compose-файлы, `deploy/`
и `production.env` обновляются на сервере вручную; автодеплой не пересоздаёт инфраструктуру.
Перед первым деплоем с воркером обновите оба Compose-файла и задайте
`AUTH__CONFIRMATION_SECRET` в `production.env`.
Коды, отправленные до перехода на HMAC, и коды от предыдущего секрета перестают
действовать. Получить новый код можно через resend. Откат удалённые хеши не восстанавливает.
`BACKEND_IMAGE` в серверном env пайплайн не переписывает: для ручного запуска
указывайте актуальный digest. Ручное скачивание приватного образа требует `docker login ghcr.io`.

| Настройки GitHub | Имя | Назначение |
| --- | --- | --- |
| Repository variable | `DEPLOY_ENABLED` | `true` включает деплой, `false` оставляет проверки и публикацию |
| Environment `production`: variable | `PROD_SSH_HOST` | IP или DNS-имя VPS |
| Environment `production`: variable | `PROD_SSH_USER` | Пользователь с доступом к Docker и `/opt/slouka` |
| Environment `production`: variable | `PROD_SSH_PORT` | SSH-порт, по умолчанию 22 |
| Environment `production`: secret | `PROD_SSH_PASSWORD` | Пароль SSH-пользователя |

### Первоначальное развёртывание

1. На Linux VPS `amd64` установить Docker Compose с поддержкой `--wait` и curl.
2. С `DEPLOY_ENABLED=false` выполнить workflow на `main`, получить опубликованный digest.
3. Разместить оба Compose-файла и `deploy/` в `/opt/slouka`, заполнить `production.env`,
   включая `BACKEND_IMAGE`. Создать каталоги данных с правами записи для контейнеров;
   `var/stalwart/etc` и `var/stalwart/data` должны принадлежать UID/GID `2000:2000`.
4. Направить `api.slouka`, `mail.slouka`, `webmail.slouka` в DNS-зоне `csmmark.me` на VPS.
   Открыть SSH и TCP 80/443/25/465/993. Поднять инфраструктуру:

   ```bash
   cd /opt/slouka
   docker compose --project-name slouka --env-file production.env \
     -f docker-compose.yaml -f docker-compose.prod.yaml \
     up -d --no-deps database redis traefik stalwart roundcube
   ```

5. Настроить Stalwart через первоначальную админку `http://127.0.0.1:8080/admin`
   с SSH-туннелем `ssh -L 8080:127.0.0.1:8080 USER@VPS`: домен `slouka.csmmark.me`,
   администратора, ящик `noreply` с паролем `SMTP__PASSWORD`, ACME HTTP-01.
   Опубликовать MX, SPF, DKIM, DMARC в DNS-зоне; у VPS-провайдера задать PTR
   `mail.slouka.csmmark.me`. После первоначальной настройки перезапустить Stalwart.
6. После готовности PostgreSQL, Redis и почты включить `DEPLOY_ENABLED=true` и запустить workflow.

### Администрирование почты

Админка Stalwart доступна только через SSH-туннель:

```bash
ssh -L 8443:127.0.0.1:8443 USER@VPS
```

Для браузера временно сопоставьте `mail.slouka.csmmark.me` с `127.0.0.1`
в локальном hosts. Затем откройте [Stalwart Admin](https://mail.slouka.csmmark.me:8443/admin).
После работы закройте туннель и удалите локальное сопоставление.

## Данные и конфиги

Данные на VPS находятся в `/opt/slouka/var/` и не отслеживаются Git:

| Сервис | Каталог |
| --- | --- |
| PostgreSQL | `var/postgresql` |
| Redis | `var/redis` |
| Traefik: сертификаты HTTPS API и веб-почты | `var/traefik/acme` |
| Stalwart: настройки, почта и сертификаты SMTP/IMAP | `var/stalwart/etc`, `var/stalwart/data` |
| Roundcube: SQLite | `var/roundcube/db` |

Конфиги из `deploy/` подключаются только для чтения: `traefik/routes.yaml` — маршруты,
`roundcube/production.php` — HTTPS-прокси и проверка почтового TLS,
`roundcube/resources.conf` и `resources.ini` — лимиты Apache/PHP.
HTTPS-сертификаты получает и продлевает Traefik; почтовые — Stalwart через ACME HTTP-01.

## Правила разработки

[Общие правила](AGENTS.md) · [Auth](src/modules/auth/AGENTS.md) ·
[Users](src/modules/users/AGENTS.md) · [Decks](src/modules/decks/AGENTS.md) ·
[Practice](src/modules/practice/AGENTS.md) · [Search](src/modules/search/AGENTS.md). Контракты API — в Swagger/OpenAPI по ссылкам выше.

## API карточек

Модуль `decks` предоставляет операции с колодами и карточками через `DecksService`.
Создание и список карточек доступны по `/api/v1/decks/{deck_id}/cards/`. Все операции доступны
подтверждённому владельцу колоды. Если карточка принадлежит другой колоде,
даже собственной, API возвращает `404`.

При создании карточки обязательны слово и хотя бы одно значение с непустым
определением (`definition`). Для каждого значения поле `examples` можно опустить
или передать `[]`. Текст определения редактируется через `PATCH`. Отдельное
удаление значения запрещено при любом количестве значений в карточке.

Для удаления примера вызовите `DELETE /{card_id}/meanings/{meaning_id}/examples/{example_id}`
относительно префикса `/api/v1/decks/{deck_id}/cards`. Можно удалить любой пример, включая последний.
После удаления последнего примера значение сохраняется с `examples: []`.

Карточка, её значения и примеры сохраняются в одной транзакции. Учебной активностью
считаются только сессии повторения. Для календаря и стрика учитывается дата принятой
оценки в часовом поясе пользователя.

[Контракт и примеры для Android](docs/android-cards-api.md).

## Словарное API

Все операции требуют Bearer access token и подтверждённый email.

| Пример запроса | Данные |
| --- | --- |
| `GET /api/v1/search?query=замак&page=1` | Белорусские толкования из `tsblm2022` и `tsbm` |
| `GET /api/v1/translate?query=собака&page=1` | Перевод с русского на белорусский из `rbs10` |
| `GET /api/v1/synonyms?query=хутка&page=1` | Белорусские синонимы из `klyshka` |

Обязательный `query` обрезается по краям и приводится к нижнему регистру. Длина после
нормализации — 1–200 символов. Управляющие символы ASCII запрещены. `page` — целое
число от 1, по умолчанию 1. Страница передаётся Verbum без изменений и относится
к словарям выбранной операции.

```json
{
  "query": "замак",
  "items": [],
  "suggestions": ["за́мак"],
  "pagination": {
    "requested_page": 999,
    "upstream_current": 999,
    "upstream_total": 3,
    "upstream_relation": "eq"
  }
}
```

`upstream_total` передаёт исходный Verbum Total. Пустая страница возвращает 200
и сохраняет подсказки. В каждом элементе `items` есть `word` и `source`
с полями `dictionary_id`, `dictionary_name`, `article_id`. Одна статья может
дать несколько элементов.

- `search` возвращает `alternative_words`, `homonym`, `grammar`, `phrases`,
  `related` и `definitions`. У каждого значения есть `number`, `text`, `notes`
  и `examples` с полями `text` и `citation`.
- `translate` возвращает `alternative_words`, `homonym`, `grammar`, `phrases`
  и `translations`. У каждого перевода есть `number`, `text` и `examples`
  (целые двуязычные примеры).
- `synonyms` возвращает строку `synonyms` с исходными пометами. Группы,
  разделённые в словаре знаком `□`, отделяются точкой с запятой.

Массивы присутствуют даже при отсутствии элементов. Отсутствующие `homonym`,
`grammar`, `number` и `citation` передаются как `null`.

Приоритет словарей задаёт порядок в `VERBUM__DICTIONARY_IDS`. Redis хранит готовые
результаты отдельно для каждого маршрута, запроса, набора словарей и страницы.
TTL задаёт `CACHE__TTL_DAYS` (минимум 30 суток). Некорректный ответ Verbum даёт 502.
Если словари операции отключены, Verbum временно недоступен или произошёл отказ Redis,
API возвращает 503.

### Проверка лимита поиска в Postman

После `make up` запустите отдельный API на порту 8001. Команда задаёт лимит поиска
в два запроса за 10 секунд и общий лимит в 60 запросов за 60 секунд.

```bash
docker compose -f docker-compose.yaml -f docker-compose.override.yaml run \
  --rm -d --name slouka-postman-api -p 127.0.0.1:8001:8000 \
  -e REDIS__KEY_PREFIX=slouka-postman \
  -e RATE_LIMIT__SEARCH_IP_MAX_REQUESTS=2 -e RATE_LIMIT__SEARCH_IP_WINDOW_SECONDS=10 \
  -e RATE_LIMIT__API_IP_MAX_REQUESTS=60 -e RATE_LIMIT__API_IP_WINDOW_SECONDS=60 backend
```

В Postman используйте Bearer access token подтверждённого аккаунта. Отправьте с
одного IP три одинаковых `GET http://127.0.0.1:8001/api/v1/search?query=замак`
подряд без пауз. Первые два ответа должны вернуть `200`, третий — `429` с
положительным `Retry-After`. Подождите указанное в заголовке число секунд и
повторите запрос. Ожидается `200`. Перед повторным прогоном дайте пройти 20 секунд
без запросов поиска с этого IP. Остановите стенд командой `docker stop slouka-postman-api`.

Схемы маршрутов доступны в `/api/v1/openapi.json`.
[Правила модуля search](src/modules/search/AGENTS.md).
