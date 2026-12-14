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

В сохранённой HTTP-трассе каждый `db.transaction` охватывает одну область UnitOfWork
до конца `db.commit` или `db.rollback`, без закрытия сессии. Проверка аккаунта и
основная операция могут открыть две последовательные области. Время области
включает работу Python и получение соединения. PostgreSQL может начать транзакцию
позже, при первом обращении к БД.

Один спан `db.SELECT`, `db.INSERT`, `db.UPDATE`, `db.DELETE` или `db.OTHER`
измеряет один вызов курсора SQLAlchemy от `before_cursor_execute` до
`after_cursor_execute` или `handle_error`. Пакетный вызов считается один раз.
Тип определяется по скомпилированному выражению, произвольный SQL относится к
`OTHER`. Время включает ожидание блокировки и обмен с сервером. Получение
соединения, последующая сборка ORM-объектов и commit измеряются за пределами
этого спана. SQL и параметры не отправляются.

По `auth.authenticate`, `auth.login.verify` и `auth.refresh` можно найти отказ
уровня Warning и его `reason`. Значения ограничены кодами `missing_token`,
`invalid_token`, `expired_token`, `revoked_token`, `account_missing`,
`device_missing` и `invalid_login`. Повтор старого refresh после ротации и
отзыв при выходе имеют общий код `revoked_token`. Неожиданные ошибки получают
статус Error без записи текста исключения.

Метрики доступны независимо от доли сохранённых трасс. Длительности указаны в секундах.

| Метрика | Интерпретация |
| --- | --- |
| `slouka.search.cache.reads` | Чтения по `operation` и `outcome`. Доля попаданий равна hit / (hit + miss). Ошибка чтения учитывается отдельно как error. Ранний 429 не вызывает чтения. |
| `slouka.search.duration` | Полная длительность HTTP по операции и результату чтения кеша, включая последующие ошибки. |
| `slouka.search.verbum.duration` | Один вызов клиента по операции, включая повторы и паузы. Число наблюдений даёт количество вызовов. |
| `slouka.practice.answer.duration` | Полная длительность HTTP по `outcome`. Число принятых ответов равно числу наблюдений accepted. Повторы replay и конфликты conflict учитываются отдельно. Сбой commit не увеличивает accepted. |
