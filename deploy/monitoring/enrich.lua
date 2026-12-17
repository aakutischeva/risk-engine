local containers = {
  ["11c38a3faa8c"] = "risk-engine-alert-dispatcher",
  ["3da84690d2e1"] = "risk-engine-alert-notifier",
  ["3f4cd60d23c3"] = "risk-engine-alert-postgres",
  ["23c6a4502569"] = "risk-engine-api",
  ["e136c2eadac4"] = "risk-engine-api-2",
  ["cafd7404b16f"] = "risk-engine-api-haproxy",
  ["642507f5786d"] = "risk-engine-backup-alert-postgres-1",
  ["4c70692733b0"] = "risk-engine-backup-postgres-1",
  ["6c1cb69c1156"] = "risk-engine-etcd",
  ["ea35ae89496c"] = "risk-engine-fluent-bit",
  ["2b1772f6ccfd"] = "risk-engine-frontend",
  ["61d51a6dab68"] = "risk-engine-grafana",
  ["486d2b02f92d"] = "risk-engine-monitoring-graylog43-1",
  ["04bd4f589f3c"] = "risk-engine-monitoring-mongodb44-1",
  ["a24fd6310114"] = "risk-engine-monitoring-opensearch1-1",
  ["48a116a7106f"] = "risk-engine-node-exporter",
  ["95bc4385593c"] = "risk-engine-notification-receiver",
  ["e219b5370970"] = "risk-engine-outbox-publisher",
  ["cb4ae9fcb24e"] = "risk-engine-pg-haproxy",
  ["db79c49d71e2"] = "risk-engine-postgres",
  ["fe62dd89837e"] = "risk-engine-postgres-exporter-1",
  ["3fd54bd7739c"] = "risk-engine-postgres-exporter-2",
  ["6a7b4f4a030d"] = "risk-engine-postgres-standby",
  ["373a52ff5c79"] = "risk-engine-prometheus",
  ["2a49e1c450ee"] = "risk-engine-rabbitmq",
  ["a195538814e8"] = "risk-engine-rabbitmq-2",
  ["89a7cbc1ff7d"] = "risk-engine-rabbitmq-3",
  ["3379753451cd"] = "risk-engine-rabbitmq-haproxy",
  ["af9ec0161f9f"] = "risk-engine-rabbitmq-metrics-proxy",
  ["1b96ab8c4cb8"] = "risk-engine-redis",
  ["98b89749f0ac"] = "risk-engine-redis-exporter",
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
