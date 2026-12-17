local containers = {
  ["11c38a3faa8c"] = "risk-engine-alert-dispatcher",
  ["3da84690d2e1"] = "risk-engine-alert-notifier",
  ["3f4cd60d23c3"] = "risk-engine-alert-postgres",
  ["3858af602d6a"] = "risk-engine-api",
  ["b62bbadc5eea"] = "risk-engine-api-2",
  ["cafd7404b16f"] = "risk-engine-api-haproxy",
  ["642507f5786d"] = "risk-engine-backup-alert-postgres-1",
  ["4c70692733b0"] = "risk-engine-backup-postgres-1",
  ["6c1cb69c1156"] = "risk-engine-etcd",
  ["ea35ae89496c"] = "risk-engine-fluent-bit",
  ["61d51a6dab68"] = "risk-engine-grafana",
  ["486d2b02f92d"] = "risk-engine-monitoring-graylog43-1",
  ["04bd4f589f3c"] = "risk-engine-monitoring-mongodb44-1",
  ["a24fd6310114"] = "risk-engine-monitoring-opensearch1-1",
  ["95bc4385593c"] = "risk-engine-notification-receiver",
  ["e219b5370970"] = "risk-engine-outbox-publisher",
  ["cb4ae9fcb24e"] = "risk-engine-pg-haproxy",
  ["db79c49d71e2"] = "risk-engine-postgres",
  ["6a7b4f4a030d"] = "risk-engine-postgres-standby",
  ["ed8bebcc074d"] = "risk-engine-prometheus",
  ["2a49e1c450ee"] = "risk-engine-rabbitmq",
  ["a195538814e8"] = "risk-engine-rabbitmq-2",
  ["89a7cbc1ff7d"] = "risk-engine-rabbitmq-3",
  ["3379753451cd"] = "risk-engine-rabbitmq-haproxy",
  ["1b96ab8c4cb8"] = "risk-engine-redis",
  ["9472c5aa30f0"] = "risk-engine-security-webhook",
}

function enrich(tag, timestamp, record)
    local path = record["source_path"] or ""
    local id = string.match(path, "/containers/([0-9a-f]+)/")

    if id then
        local short_id = string.sub(id, 1, 12)
        local service = containers[short_id] or "unknown-container"

        -- Исключаем технические журналы самого мониторинга
        if service == "risk-engine-fluent-bit"
            or string.match(service, "^risk%-engine%-monitoring%-") then
            return -1, timestamp, record
        end

        record["service"] = service
        record["container_id"] = short_id
    else
        record["service"] = "ubuntu-host"
    end

    return 2, timestamp, record
end
