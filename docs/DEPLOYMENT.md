# Сборка, развёртывание и безопасная эксплуатация

Эта инструкция предназначена для существующего учебного стенда `/home/anna/risk-engine` на Ubuntu. **Она не заменяет процедуру первичной инициализации PostgreSQL Patroni и RabbitMQ Cluster на чистых томах.**

## 1. Предварительные требования

- Docker Engine + Compose v2, Git, доступ по SSH, Linux/Ubuntu.
- Подготовленные секреты `.env` и ранее инициализированные тома PostgreSQL, RabbitMQ, etcd.
- Значения `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` и `RISK_ENGINE_SESSION_SECRET` для API1/API2 должны совпадать с действующим стендом.
- Для мониторинга убедиться, что `GRAFANA_ADMIN_PASSWORD` задан в локальном `.env`, если `deploy/metrics/compose.yml` его использует.
- `.env`, ключи TLS, пароли, `.secrets/`, дампы и production-логи не должны попадать в Git.

Перед любыми изменениями:

```bash
cd /home/anna/risk-engine
git status -sb
git remote -v
sudo docker ps --format 'table {{.Names}}\t{{.Status}}'
```

Не применять `docker compose down -v`, `docker volume prune`, `docker system prune --volumes` на рабочем стенде.

## 2. Compose-проекты

| Контур | Compose-файл | Проект Compose | Примечание |
|---|---|---|---|
| Основной | `docker-compose.yml` | `risk-engine` | API и инфраструктура основного набора |
| API HA / HTTPS | `deploy/ha/compose.yml` | `risk-engine-ha` | API2 и HAProxy |
| UI | `frontend/compose.yml` | `risk-engine-frontend` | Отдельный frontend |
| Метрики | `deploy/metrics/compose.yml` | `risk-engine-metrics` | Prometheus, Grafana и exporters |
| Дополнения к основному стенду | `docker-compose.standby.yml`, `docker-compose.dcs.yml`, `docker-compose.patroni.yml`, `docker-compose.haproxy.yml`, `docker-compose.rabbitmq-ha.yml`, `docker-compose.rabbitmq-proxy.yml` | Согласовать с основным проектом | HA PostgreSQL/RabbitMQ |
| Backup | `docker-compose.backup.yml` | Проверить текущий project name | Резервные копии двух PostgreSQL |
| Логи/Graylog | `deploy/monitoring/` | Уточнить фактический Compose на стенде | Fluent Bit / Graylog / OpenSearch |

Проекты могут совместно использовать заранее созданные Docker-сети. Изменение `-p` может привести к созданию **других** ресурсов и сетей, поэтому использовать проверенные имена проектов.

### Сначала только проверяем конфигурацию

```bash
cd /home/anna/risk-engine
sudo docker compose --env-file .env -p risk-engine -f docker-compose.yml config -q
sudo docker compose --env-file .env -p risk-engine-ha -f deploy/ha/compose.yml config -q
sudo docker compose --env-file .env -p risk-engine-frontend -f frontend/compose.yml config -q
sudo docker compose --env-file .env -p risk-engine-metrics -f deploy/metrics/compose.yml config -q
```

`config -q` проверяет Compose-файл; он **не гарантирует** работоспособность сервисов и не создаёт контейнеры.

## 3. Сборка Docker-образов

```bash
sudo docker compose --env-file .env -p risk-engine -f docker-compose.yml build api
sudo docker compose --env-file .env -p risk-engine-frontend -f frontend/compose.yml build
```

`build` обновляет локальные образы, но не перезапускает уже работающие контейнеры. Для защиты достаточно показать успешную сборку образов, `docker ps` и HTTP-проверки. Не пересоздавайте базы/брокер ради снимка.

## 4. Безопасное обновление API-реплик

Обновлять их **по одной** и проверять `/ready` после старта. Прежде чем применять изменения, сверить зависимости и image ID. Известная проверенная команда для API2:

```bash
sudo docker compose --env-file .env -p risk-engine-ha \
  -f deploy/ha/compose.yml up -d --no-deps --no-build --force-recreate api-replica
```

Команда пересоздаёт только API2, но вызовет короткое прерывание работы этой реплики. Перед запуском нужна доступная API1 и уже собранный нужный образ. Также в проекте есть `deploy/ha/update-api-replica.sh` — предпочтительно использовать проверенный сценарий из репозитория.

После перезапуска:

```bash
sudo docker inspect -f '{{.Name}} | {{.State.Status}} | {{if .State.Health}}{{.State.Health.Status}}{{end}}' \
  risk-engine-api risk-engine-api-2

for c in risk-engine-api risk-engine-api-2; do
  sudo docker exec "$c" python -c \
    'from urllib.request import urlopen; r=urlopen("http://127.0.0.1:8000/ready",timeout=10); print(r.status,r.read().decode())'
done
```

Обе реплики должны иметь одинаковый секрет сессии и корректные credentials БД. Проверки `/health` без `/ready` для этого недостаточно.

## 5. Проверка публичного веб-входа

```bash
curl -ksS -o /dev/null -w '/login  HTTP %{http_code}\n' https://127.0.0.1:8443/login
curl -ksS -o /dev/null -w '/health HTTP %{http_code}\n' https://127.0.0.1:8443/health
curl -ksS -o /dev/null -w '/ready  HTTP %{http_code}\n' https://127.0.0.1:8443/ready
curl -ksS -o /dev/null -w '/_internal HTTP %{http_code}\n' https://127.0.0.1:8443/_internal/ui/bootstrap
```

Публично `/ready` и `/_internal/ui/bootstrap` должны давать 403. Не путать успешный внутренний `/ready = 200` с публичной доступностью этого служебного endpoint.

### Доступ с Windows-ноутбука

На Windows PowerShell, при подключённом SSH:

```powershell
ssh -N -o ExitOnForwardFailure=yes `
  -L 8443:127.0.0.1:8443 `
  -L 3000:127.0.0.1:3000 `
  -L 9090:127.0.0.1:9090 `
  -L 9000:127.0.0.1:9000 `
  anna@IP_UBUNTU
```

Заменить `IP_UBUNTU` на собственный IP Ubuntu. Локальные порты на Windows должны быть свободны. Открывать именно **`https://127.0.0.1:8443/login`**, а не `http://...:8443`.

- Веб-приложение: `https://127.0.0.1:8443/login`
- Grafana: `http://127.0.0.1:3000`
- Prometheus: `http://127.0.0.1:9090/targets`
- Graylog: `http://127.0.0.1:9000` (если данный порт действительно опубликован на стенде).

## 6. Проверки HA без нарушения работы

```bash
# Состояние двух API и веб-сервиса:
sudo docker inspect -f '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' \
  risk-engine-api risk-engine-api-2 risk-engine-frontend

# Роли PostgreSQL (имена контейнеров не отражают постоянные роли):
for c in risk-engine-postgres risk-engine-postgres-standby; do
  echo "$c"
  sudo docker exec "$c" psql -U riskengine -d riskengine -Atqc \
    "SELECT CASE WHEN pg_is_in_recovery() THEN 'REPLICA' ELSE 'PRIMARY' END;"
done

# RabbitMQ quorum:
sudo docker exec risk-engine-rabbitmq-2 \
  rabbitmq-queues quorum_status --vhost risk_engine risk.alerts
```

Приведённые команды читают состояние. Плановые тесты SIGKILL/stop проводятся отдельно, с планом восстановления и только при достаточном кворуме.

## 7. Сбор логов и технический мониторинг

- Prometheus Targets: `http://127.0.0.1:9090/targets`.
- Prometheus Rules: `http://127.0.0.1:9090/rules`.
- Grafana: три JSON-дэшборда в `deploy/metrics/grafana/provisioning/dashboards/json/`.
- Provisioning-файлы, включая `provider.yml`, должны быть доступны на чтение пользователю Grafana внутри контейнера (в проверенном стенде UID 472).
- Graylog: `Alerts → Alerts & Events` для `CRITICAL_API_DOWN` и `WARN_API_PATH_SCAN`.

## 8. Безопасное резервное копирование и восстановление

```bash
sudo docker ps -a --filter name=risk-engine-backup
sudo docker logs --tail 30 risk-engine-backup-postgres-1
sudo docker logs --tail 30 risk-engine-backup-alert-postgres-1
```

`pg_restore` испытывать **только на изолированной тестовой PostgreSQL**, не поверх рабочей. Тестовые времена восстановления задокументированы в [TEST_RESULTS.md](TEST_RESULTS.md).

## 9. Публикация изменений на GitHub

```bash
cd /home/anna/risk-engine
git status -sb
git fetch origin
git rev-list --left-right --count main...origin/main
# При отсутствии расхождений и после визуальной проверки изменений:
git add README.md docs/
git diff --cached --check
git diff --cached --stat
git diff --cached --name-only
git commit -m "docs: document current Risk Engine architecture and course evidence"
git push origin main
```

Если есть новые коммиты в `origin/main`, сначала выполнить безопасную интеграцию (`git pull --ff-only origin main` для ветки без локальных расхождений); при конфликте остановиться, ничего не форсировать. **Никогда не использовать `git push --force` ради обновления README.**
