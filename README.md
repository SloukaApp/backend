# Slouka backend

Slouka помогает учить белорусские слова. В приложении можно найти толкование,
перевод с русского или синонимы, собрать карточки в колоду и повторять слова.
По оценкам ответов сервер назначает следующее повторение через 1–365 дней.
Колоду можно открыть по ссылке, а другой пользователь сможет сохранить свою копию.

API работает на Python 3.14 и FastAPI. PostgreSQL хранит аккаунты, карточки и историю
повторений. Redis используется для кеша, лимитов запросов и очереди писем Taskiq.

[Swagger](https://api.slouka.csmmark.me/api/v1/docs) · [OpenAPI](https://api.slouka.csmmark.me/api/v1/openapi.json) · [GitHub Actions](https://github.com/SloukaApp/backend/actions)

## Локальный запуск

Понадобятся Docker Compose, Make и uv. Начните с установки зависимостей и создания `.env` в каталоге `backend/`.

```bash
uv sync
cp -n .env.template .env
```

В `.env` задайте пароль PostgreSQL в `DB__PASSWORD` и `DB__DSN`. Если в пароле есть
спецсимволы, закодируйте их в URL (например, `@` → `%40`) и задайте также
`DB__CONTAINER_DSN` с узлом `database:5432`. В `DB__PASSWORD` оставьте исходный пароль.

Укажите `PGADMIN_DEFAULT_EMAIL` и `PGADMIN_DEFAULT_PASSWORD`. Для `AUTH__JWT_SECRET`
и `AUTH__CONFIRMATION_SECRET` нужны два разных значения длиной от 32 символов каждое.
Для генерации выполните команду дважды.

```bash
uv run python -c 'import secrets; print(secrets.token_urlsafe(32))'
```

Проверьте конфигурацию и запустите сервисы. Миграции применятся автоматически.

```bash
make config
make up
```

Откройте [локальный Swagger](http://localhost:8000/api/v1/docs) и зарегистрируйтесь
через `POST /api/v1/auth/register`. Письмо с кодом появится в [Mailpit](http://localhost:8025).
В запросе `POST /api/v1/auth/confirm-email` передайте адрес в поле `email`, а код в `token`,
чтобы получить токены доступа и обновления.

`make ps` покажет состояние сервисов, `make logs` — логи, `make stop` остановит окружение.

## Метрики и трассировка

Для локального запуска Logfire не нужен. Чтобы включить экспорт, задайте в `.env`
`LOGFIRE__ENABLED=true` и укажите ключ проекта Logfire EU в `LOGFIRE__TOKEN`.
Перезапустите API.

На [дашборде Logfire](https://logfire-eu.pydantic.dev/mark-cesium/slouka/dashboards/slouka-backend-http)
выберите окружение из `APP__ENV` — `development` (по умолчанию), `sandbox` или `production`.
По заголовку ответа `X-Request-ID` можно найти запрос в логах по полю `request_id`
и сохранённую трассу в Logfire по `trace_id`.
