# Risk Engine — защищённая микросервисная антифрод-система

Учебный проект по дисциплине **«Безопасность высоконагруженных систем»**. Система оценивает риск платёжных транзакций, сохраняет результаты, публикует события и доставляет уведомления. Проект демонстрирует сегментацию, отказоустойчивость отдельных компонентов, балансировку, встроенные механизмы защиты и мониторинг.

> **Статус:** развёрнутый прототип на **одной Ubuntu VM**, Docker Compose. Проверены сценарии отказа отдельных API-реплик, узла PostgreSQL и лидера RabbitMQ. Отказоустойчивость всей VM **не обеспечивается**. Некоторые целевые эксплуатационные показатели остаются проектными, а не гарантированными.
>
> **Происхождение:** за основу взят [jmello04/risk-engine](https://github.com/jmello04/risk-engine). Исходный Fraud Engine и его правила интегрированы в расширенную учебную архитектуру; авторство и лицензия MIT исходного проекта сохраняются.

## Содержание

- [Функциональность](#функциональность)
- [Актуальная архитектура](#актуальная-архитектура)
- [Ключевые компоненты](#ключевые-компоненты)
- [Как проверить развёрнутый стенд](#как-проверить-развёрнутый-стенд)
- [Проверенные результаты](#проверенные-результаты)
- [Защита и наблюдаемость](#защита-и-наблюдаемость)
- [Документация](#документация)
- [Ограничения](#ограничения)

## Функциональность

- Приём транзакций через FastAPI, расчёт `fraud_score` и `risk_level`, объяснения сработавших правил.
- Идемпотентность `POST /transactions` по идентификатору транзакции.
- PostgreSQL `riskengine` для операций, результатов оценки и `outbox_events`; миграции Alembic и SQL-снимки схем.
- Redis для счётчиков активности и Cache-Aside (`X-Cache: MISS` → `HIT`).
- Transactional Outbox, RabbitMQ Quorum Queues, дедупликация потребителем и независимая PostgreSQL `alertengine`.
- Alert Dispatcher и Webhook Receiver с проверкой HMAC-SHA256 и защитой от повторной обработки.
- Отдельный веб-сервис frontend: страницы входа, пользователя и администратора, карточки операций и расследование кейсов.
- Роли `user`, `analyst`, `admin`, серверные проверки RBAC, сессии и CSRF-защита форм.
- Две API-реплики за HAProxy; `/health` проверяет процесс, `/ready` дополнительно проверяет подключение к БД.
- TLS на публичном веб-входе, IP ACL и три правила WAF на HAProxy.
- PostgreSQL 16 Primary/Replica под Patroni + etcd, трёхузловой RabbitMQ c Raft/Quorum Queues.
- Резервное копирование и тестовое восстановление обеих баз.
- Prometheus + Grafana (Infrastructure, PostgreSQL HA, Reliability & SLO), Graylog + Fluent Bit.

## Актуальная архитектура

```mermaid
flowchart TD
  Browser[«Браузер пользователя»] -->|HTTPS :8443| WebHA[«HAProxy: TLS, ACL, WAF, балансировка»]
  WebHA -->|GET веб-страниц| Front[«Frontend FastAPI:8001»]
  WebHA -->|API и POST форм| API1[«FastAPI API 1»]
  WebHA -->|API и POST форм| API2[«FastAPI API 2»]
  Front -->|Внутренние JSON-запросы :18080| WebHA

  API1 --> Redis[«Redis Cache-Aside»]
  API2 --> Redis
  API1 --> PGHA[«HAProxy PostgreSQL»]
  API2 --> PGHA
  PGHA --> PG1[«PostgreSQL Primary / Patroni»]
  PGHA --> PG2[«PostgreSQL Replica / Patroni»]
  PG1 <-->|WAL async| PG2
  DCS[«etcd»] <-.-> PG1
  DCS <-.-> PG2

  PGHA --> Publisher[«Outbox Publisher»]
  Publisher --> MQHA[«HAProxy RabbitMQ»]
  MQHA --> MQ[«RabbitMQ x3 / Quorum Queue / Raft»]
  MQ --> Notifier[«Alert Notifier»]
  Notifier --> AlertDB[«Alert PostgreSQL»]
  AlertDB --> Dispatcher[«Alert Dispatcher»]
  Dispatcher -->|HMAC-SHA256 webhook| Receiver[«Webhook Receiver»]

  API1 -.->|метрики| Prom[«Prometheus»]
  API2 -.->|метрики| Prom
  PG1 -.->|экспортёры| Prom
  MQ -.->|экспортёры| Prom
  Prom --> Graf[«Grafana»]
  Logs[«Логи компонентов»] --> Fluent[«Fluent Bit»]
  Fluent --> Gray[«Graylog / OpenSearch»]
```

Схема логическая: сети, точные порты и переменные окружения определяются Compose-файлами. Patroni может менять роли PostgreSQL, поэтому имя контейнера не равно постоянной роли Primary. Межсервисный HTTP внутри Docker не следует путать с публичным TLS-каналом.

Полное описание: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Ключевые компоненты

| Контур | Сервисы / технологии | Назначение |
|---|---|---|
| Веб | `frontend/`, `deploy/ha/`, HAProxy | Авторизация, интерфейсы, TLS, IP ACL, WAF и балансировка |
| Вычисления | FastAPI API 1 / API 2, Fraud Engine | Анализ транзакций и API |
| Данные | PostgreSQL, Patroni, etcd, PostgreSQL HAProxy | Хранение операций и переключение Primary |
| Кэш | Redis | Cache-Aside и счётчики активности |
| События | Outbox Publisher, RabbitMQ x3, Quorum Queues | Устойчивая передача событий |
| Уведомления | Alert Notifier, Alert PostgreSQL, Dispatcher, Receiver | Обработка, дедупликация и HMAC webhook |
| Наблюдаемость | Prometheus, Grafana, Fluent Bit, Graylog | Метрики, журналы и оповещения |
| Восстановление | `docker-compose.backup.yml`, `pg_dump`, `pg_restore` | Резервные копии двух PostgreSQL |

## Как проверить развёрнутый стенд

Все команды ниже рассчитаны на **уже настроенную Ubuntu VM** в корне репозитория. Они не выполняют миграции, не пересоздают контейнеры и не изменяют базу данных.

```bash
cd /home/anna/risk-engine

# Проверка конфигураций с корректной подстановкой переменных из .env:
sudo docker compose --env-file .env -p risk-engine \
  -f docker-compose.yml config -q
sudo docker compose --env-file .env -p risk-engine-ha \
  -f deploy/ha/compose.yml config -q
sudo docker compose --env-file .env -p risk-engine-frontend \
  -f frontend/compose.yml config -q
sudo docker compose --env-file .env -p risk-engine-metrics \
  -f deploy/metrics/compose.yml config -q

# Состояние контейнеров:
sudo docker ps --format 'table {{.Names}}\t{{.Status}}'

# Публичные проверки через локальный HTTPS-вход:
curl -ksS -o /dev/null -w 'login: %{http_code}\n' https://127.0.0.1:8443/login
curl -ksS -o /dev/null -w 'health: %{http_code}\n' https://127.0.0.1:8443/health
curl -ksS -o /dev/null -w 'ready public: %{http_code}\n' https://127.0.0.1:8443/ready
```

Ожидаемо: `/login` и `/health` — HTTP 200; публичный `/ready` — **HTTP 403** (`internal-only`). Внутри обеих API-реплик `/ready` должен отвечать HTTP 200 при доступной БД. Подробные инструкции, в том числе SSH-туннели, сборка образов, порядок перезапуска реплик и подготовка `.env`: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

> **Не использовать `docker compose down -v`, не удалять Docker volumes и не пересоздавать рабочие базы перед защитой.** Чистая установка кластеров PostgreSQL/etcd/RabbitMQ требует отдельной инициализации; набор Compose-файлов не гарантирует автоматической настройки HA на пустом хосте.

## Проверенные результаты

| Эксперимент | Зафиксированный результат |
|---|---|
| Отказ API 1 | API 2 продолжил обслуживать HTTPS-запросы, `X-Risk-Backend: api2`, HTTP 200 |
| `/ready` | HTTP 200 внутри каждой API при подключении к БД, HTTP 403 через публичный HAProxy |
| PostgreSQL HA | Новый Primary обнаружен за **31,397 с** после контролируемого SIGKILL |
| RabbitMQ Quorum | Новый лидер выявлен за **30 с**, кворум 2 из 3 сохранён |
| Notifier и Publisher | Доставка после восстановления: **1,777 с** и **2,100 с** соответственно, по отдельным тестам |
| Восстановление из дампов | `riskengine`: **3,542 с**; `alertengine`: **3,448 с** на учебных данных |
| HTTP GET нагрузка (внутренний HAProxy) | 1/5/10 клиентов: **1,81 / 8,11 / 15,77 RPS**, без ошибок в данном прогоне |
| Распределение нагрузки | API 1 / API 2: **8/7**, **35/35**, **67/67** |
| Graylog | Зарегистрированы `CRITICAL_API_DOWN` и `WARN_API_PATH_SCAN` |

Числа относятся к конкретным экспериментам на одной VM и **не являются SLA**. Нагрузочный тест проверяет внутренний GET endpoint; публичный WAF не отключался. Детали и ограничения: [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md).

## Защита и наблюдаемость

- **HAProxy:** HTTPS :8443, IP ACL, 10 запросов в минуту с одного IP, фильтрация отдельных сигнатур SQL injection и path traversal, запрет публичных `/_internal/*` и `/ready`.
- **RBAC/CSRF:** полномочия проверяются сервером, а не только скрытием кнопок UI. Демонстрация: пользователь получает доступ к `/user`, но не к `/admin`.
- **Prometheus:** прикладные `risk_engine_http_requests_total` и `risk_engine_http_request_duration_seconds_*`, а также exporters PostgreSQL, RabbitMQ, Redis, HAProxy и Linux.
- **Grafana:** Infrastructure, PostgreSQL HA, Reliability & SLO. В тестовом окне фиксировалась доступность 100%; `MTBF/MTTR = No data` означает недостаток событий отказа, а не нулевое время восстановления.
- **Graylog:** поиск журналов и реальные события `CRITICAL_API_DOWN` / `WARN_API_PATH_SCAN` (создание событий не доказывает отправку уведомлений во внешний канал).

Документированные настройки и инструкции проверки: [docs/SECURITY_MONITORING.md](docs/SECURITY_MONITORING.md).

## Документация

| Документ | Содержание |
|---|---|
| [ARCHITECTURE](docs/ARCHITECTURE.md) | Контуры, связи, HA, модели доставки, Docker-сети |
| [DEPLOYMENT](docs/DEPLOYMENT.md) | Проверки, сборка, развертывание, SSH-туннели, безопасное обновление |
| [SECURITY_MONITORING](docs/SECURITY_MONITORING.md) | TLS, WAF, RBAC, CSRF, Prometheus, Grafana, Graylog |
| [TEST_RESULTS](docs/TEST_RESULTS.md) | Подтверждённые эксперименты, нагрузка, оговорки |
| [COURSE_CHECKLIST](docs/COURSE_CHECKLIST.md) | Десять этапов курса и их демонстрации |
| [TEAM_RESPONSIBILITIES](docs/TEAM_RESPONSIBILITIES.md) | Логическое распределение задач между участниками |

## Ограничения

1. Все сервисы размещены на одной VM; падение хоста остаётся общей точкой отказа.
2. В составе стенда есть одиночные HAProxy и etcd, а Alert PostgreSQL не имеет автоматического standby.
3. Асинхронная WAL-репликация не гарантирует нулевую потерю последних данных.
4. Локальные резервные копии требуют внешнего хранилища и политики ретенции для полноценной отказоустойчивости.
5. WAF на базе ACL HAProxy демонстрирует конкретные правила, но не заменяет полнофункциональную WAF-платформу.
6. RTO, RPO, MTTR, MTBF и SLO в проектной таблице — **цели**; единичные эксперименты не доказывают их стабильное выполнение.
7. Сертификат учебного стенда может быть самоподписанным; наличие TLS не равно доверию публичного CA.

**Лицензия:** MIT. Авторство исходного Fraud Engine: [jmello04/risk-engine](https://github.com/jmello04/risk-engine).
