# Архитектура Risk Engine — декабрь 2026

## Принципы

Risk Engine организован в два функциональных контура: (1) приём/оценка транзакций и доступность основной БД; (2) публикация/обработка событий и доставка уведомлений. Над ними расположен внешний веб-контур, а общими для обоих являются сетевая изоляция, безопасность, мониторинг и восстановление.

Система функционирует на одной Ubuntu VM. Docker Compose предоставляет изоляцию процессов и сетей, но не распределяет сервисы по физически независимым узлам. В документации термины «API 1 / API 2» обозначают контейнерные реплики, а не разные VM.

## Внешний веб-контур

| Элемент | Реализация | Роль |
|---|---|---|
| HAProxy для API/UI | `deploy/ha/haproxy.cfg` | HTTPS, ACL, WAF, Round Robin, readiness |
| Frontend | `frontend/app.py`, `frontend/templates/`, `frontend/compose.yml` | `/login`, `/user`, `/admin`, `/admin/cases`, карточка кейса |
| API 1 | основной FastAPI в проекте `risk-engine` | Проверка сессии, CSRF, RBAC, маршруты API, бизнес-логика |
| API 2 | `deploy/ha/compose.yml` (`api-replica`) | Дополнительная реплика того же API и образа |

Публичные GET-запросы к страницам интерфейса проходят через HAProxy во frontend. Формы и API обслуживаются backend. Frontend получает защищённые JSON-данные от backend через отдельный **внутренний** listener HAProxy на :18080; данный listener не публикуется на хосте. Снаружи `/_internal/ui/*` и `/ready` отклоняются.

### Два вида проверки состояния

- `GET /health`: жизнеспособность процесса FastAPI (может отвечать 200 при недоступности БД).
- `GET /ready`: выполнение `SELECT 1` в PostgreSQL, 200 при успешной проверке; 503 при ошибке соединения, которую обработчик смог перехватить.
- HAProxy проверяет backend через `/ready` и исключает неготовую API из балансировки. Публичный доступ к `/ready` закрыт (403).

Критически важно держать одинаковый `RISK_ENGINE_SESSION_SECRET` у обеих API-реплик, иначе после переключения может перестать проверяться сессия. При создании API2 используйте `--env-file .env`: без этого ранее возникал неверный пароль PostgreSQL, хотя `/health` отвечал 200.

## Контур транзакций

1. FastAPI получает транзакцию и применяет исходный Fraud Engine с пятью правилами (`HighAmountRule`, `VelocityRule`, `NightTimeRule`, `RoundAmountRule`, `SelfTransferRule`).
2. Формируется `fraud_score` и `risk_level` (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`).
3. Проверяется идемпотентность по `transaction_id`: повторный запрос не создаёт вторую запись.
4. PostgreSQL `riskengine` фиксирует транзакцию, результат оценки и запись в `outbox_events` в одной транзакции БД.
5. Redis поддерживает счётчики интенсивности и кэширование чтения Cache-Aside.

Основная PostgreSQL: **две инстанции PostgreSQL 16** с Patroni и etcd, асинхронной потоковой WAL-репликацией. PostgreSQL HAProxy направляет клиентские подключения к действующему Primary. После аварийного переключения бывший Primary может вернуться как Replica. Сохранность последних транзакций при async WAL не гарантирована без отдельного RPO-тестирования.

## Контур событий и уведомлений

1. **Outbox Publisher** выбирает события с `published_at IS NULL`, публикует `transaction.scored` через RabbitMQ HAProxy и после подтверждения отмечает успешную публикацию.
2. **RabbitMQ** объединяет три брокера; очереди `risk.alerts` и `risk.alerts.dead` используют quorum/консенсус Raft; для большинства требуется 2 из 3 голосующих участников.
3. **Alert Notifier** обрабатывает сообщения и дедуплицирует их по идентификатору события.
4. В независимой **Alert PostgreSQL `alertengine`** хранятся `processed_events` и `alert_notifications`.
5. **Alert Dispatcher** доставляет уведомления Webhook Receiver, подписывая запросы HMAC-SHA256. Receiver проверяет подпись и отклоняет изменённое тело.

Используется доставка **at least once**: повторная публикация/обработка возможна, поэтому обязательны идемпотентность транзакций и дедупликация событий. Нельзя описывать контур как «строго exactly once».

## Docker-сети и фильтрация

| Сегмент | Предназначение |
|---|---|
| `tx_db` | API, Publisher и основная PostgreSQL / HAProxy |
| `tx_cache` | API и Redis; также необходимые связи внешнего HAProxy/frontend |
| `events` | Publisher, RabbitMQ x3, RabbitMQ HAProxy, Notifier |
| `alert_db` | Notifier, Dispatcher и `alertengine` |
| `webhook` | Dispatcher и Receiver |
| `ha_control` | Patroni/PostgreSQL и etcd |

Фактические Docker-сети именуются с префиксом проекта, а состав интерфейсов зависит от Compose. Сетевой экран использует `iptables`, цепочку `RISK_ENGINE_SEG` из `DOCKER-USER` и ограничения `raw PREROUTING`. Права на маршруты HTTP и доступ по IP дополнительно контролируются HAProxy. Одна лишь сегментация Docker-сетей не заменяет проверку разрешённых и запрещённых соединений.

## Мониторинг

| Уровень | Технологии | Содержимое |
|---|---|---|
| API | Собственные метрики FastAPI | Число запросов `risk_engine_http_requests_total`; длительность `risk_engine_http_request_duration_seconds_*` |
| Инфраструктура | Prometheus + exporters | Linux/node, PostgreSQL, Redis, RabbitMQ, HAProxy, API |
| Представление | Grafana | Infrastructure; PostgreSQL HA; Reliability & SLO |
| Журналы ИБ | Fluent Bit + Graylog + OpenSearch | Централизованный поиск сервисных и security-событий |
| Оповещения | Graylog, Prometheus rules | `CRITICAL_API_DOWN` и `WARN_API_PATH_SCAN`; отдельные правила PostgreSQL |

`CRITICAL_API_DOWN` и `WARN_API_PATH_SCAN` зарегистрированы в Graylog как alerts. Это доказывает создание событий мониторинга, но не доказывает доставку письма или внешнего уведомления, если не подтверждён канал доставки.

## Основные точки отказа и ограничения

- Единственный физический/виртуальный хост, одиночный etcd, отдельные HAProxy и Alert PostgreSQL остаются потенциальными точками отказа.
- Отказоустойчивость PostgreSQL/RabbitMQ демонстрируется на контейнерном уровне; это не подтверждает сохранность при уничтожении VM.
- Системный SLO 99,5% относится к выбранному SLI и периоду наблюдения, а не автоматически к каждому компоненту.
- Резервные копии на той же VM не защищают от потери всего диска; для эксплуатации требуется независимое хранилище и подтверждённая политика восстановления.
