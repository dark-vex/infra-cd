# ---------------------------------------------------------------------------
# Pre-emptive alert: Grafana Cloud active-series approaching the account's
# real ingestion-rejection limit of 15,000 (confirmed live via a real
# remote-write incident, 2026-08-26, err-mimir-max-active-series 429s) -
# distinct from and higher than the 10,000 included-series (billing) figure,
# a separate, softer threshold governing overage cost, not a hard block.
#
# Reframed 2026-09-30 (was >9000, framed around the 10,000 billing figure):
# a 2026-09-29/30 cardinality audit (see terraform/CLAUDE.md's "Metrics usage
# audit" section) found this repo's real baseline now runs ~11,500-13,300
# active series - durably and knowingly above both the old 9,000 alert
# threshold and the ≤9,500 working target, an accepted tradeoff, not a
# regression. At the old threshold this alert was permanently `firing` with
# zero signal value (never resolves, so it stops being an actionable
# warning). Raised to >13,500 for 6h - genuine early warning before the real
# 15,000 hard cap, not the softer billing figure. Sustained baseline over the
# preceding 7 days peaked at ~13,071 - only ~430 below this new threshold, so
# expect this to still fire occasionally under normal drift, not just in a
# genuine emergency.
#
# Caveat (not fixed here): this `for: 6h` window guards against slow drift
# toward the cap, not a sudden step change - Mimir enforces the 15,000
# ingestion limit live, independent of this alert, and `for` only delays the
# Slack notification, it doesn't delay or prevent rejection. A haproxy-
# ingress-sized surprise (~6,471 series against an estimated low-hundreds,
# this repo's own precedent) landing from the current ~12,000-13,000
# baseline would blow past 15,000 almost immediately, likely before this
# rule's 6h window elapses. The actual guard against that class of surprise
# is this repo's "two-step land" process (annotate-only PR, confirm live
# cardinality before building anything on top - see the cardinality-budget
# discipline section) - not this alert.
#
# Routing: this rule uses a per-rule `notification_settings` override to send
# straight to the infra Slack contact point, instead of a `grafana_notification_policy`
# resource. `grafana_notification_policy` manages the *entire* org-wide policy
# tree as a singleton — since this org's existing policy tree isn't managed by
# this repo (and isn't readable with the current service account's
# permissions), defining it here risks silently overwriting routing for
# unrelated, pre-existing alerts. The per-rule override is additive and safe.
# ---------------------------------------------------------------------------

# Dedicated Grafana Cloud Slack webhook (channel #infrastructure; split from
# Flux CD notifications in CODE-165, item `slack-url`).
data "onepassword_item" "slack_webhook" {
  vault = "66qfxcmgwlhutunx6slav6fyve"
  uuid  = "hvl3ggxc2qphqc3h434svskhka"
}

# State hand-off from deprecated grafana_contact_point.infra_slack (CODE-189).
# Remove these removed/import blocks in a follow-up cleanup PR after apply
# confirms a clean no-op plan.
removed {
  from = grafana_contact_point.infra_slack

  lifecycle {
    destroy = false
  }
}

import {
  to = grafana_apps_notifications_receiver_v1beta1.infra_slack
  id = "0l9ao8e7gkinoc0sqhegedecl"
}

resource "grafana_apps_notifications_receiver_v1beta1" "infra_slack" {
  metadata {
    uid = "0l9ao8e7gkinoc0sqhegedecl"
  }

  spec {
    title = "infra-slack"

    slack_v1 {
      uid = "eg7n5gy2ycetcc"
      # The item is a 1Password "API Credential"; its `hostname`-purpose field
      # is labeled "address" in the vault and holds the Slack webhook URL.
      url = data.onepassword_item.slack_webhook.hostname
    }
  }
}

resource "grafana_rule_group" "active_series_guard" {
  name             = "active-series-guard"
  folder_uid       = grafana_folder.alerting.uid
  interval_seconds = 300

  rule {
    name           = "GrafanaCloudActiveSeriesNearLimit"
    condition      = "B"
    for            = "6h"
    no_data_state  = "NoData"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-usage"
      model = jsonencode({
        refId         = "A"
        expr          = "max(grafanacloud_instance_active_series)"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [13500]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "warning"
    }

    annotations = {
      summary     = "Grafana Cloud active series is approaching the 15,000 ingestion-rejection limit"
      description = "max(grafanacloud_instance_active_series) on grafanacloud-usage has been above 13500 for 6h - within 1,500 series of the tenant's real ingestion-rejection limit of 15,000 (confirmed live via err-mimir-max-active-series 429s, 2026-08-26). This repo's accepted working baseline runs ~11,500-13,300 (see the 'Cardinality-budget discipline' section of terraform/CLAUDE.md and the Confluence page 'Grafana Cloud metrics audits (2026)') - this firing means growth beyond that baseline, not the baseline itself. Check `count by(cluster)({__name__=~\".+\"})` on grafanacloud-prom to find the growth source."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }

  # Samples rejected at ingestion for any reason (series cap, out-of-order,
  # per-metric limits). 2026-12-26: about 2.9/s while at 14,7xx of 15,000
  # active series, about 0.5/s after the pve-monitoring series drop; the
  # series-count alert above cannot see this. 1/s for 15m leaves headroom over
  # the residual baseline and still catches a real rejection episode.
  rule {
    name           = "GrafanaCloudSamplesDiscarded"
    condition      = "B"
    for            = "15m"
    no_data_state  = "NoData"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-usage"
      model = jsonencode({
        refId         = "A"
        expr          = "sum(grafanacloud_instance_samples_discarded_per_second)"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [1]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "warning"
    }

    annotations = {
      summary     = "Grafana Cloud is discarding samples at ingestion"
      description = "sum(grafanacloud_instance_samples_discarded_per_second) on grafanacloud-usage has been above 1/s for 15m. Check the Grafana Cloud usage page for the reason (active-series cap of 15,000, out-of-order or too-old samples, per-metric limits) and the sender that is rejected."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }
}

# ---------------------------------------------------------------------------
# Weekly Postgres DB backup CronJobs (nextcloud-db-backup, harbor-db-backup)
# failed silently for an extended period before being caught manually (see
# clusters/kubenuc/apps/{nextcloud,harbor}/manifests/backup.yml). This alert
# closes that gap using kube_job_status_failed, which kube-state-metrics
# already emits for every Job object - zero new scrape targets/series added.
# no_data_state is OK: the series only exists while the (already-failed) Job
# object exists in the cluster, so its absence means no failure to report.
# ---------------------------------------------------------------------------
resource "grafana_rule_group" "backup_cronjob_guard" {
  name             = "backup-cronjob-guard"
  folder_uid       = grafana_folder.alerting.uid
  interval_seconds = 300

  rule {
    name           = "WeeklyDbBackupFailed"
    condition      = "B"
    for            = "5m"
    no_data_state  = "OK"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "max(kube_job_status_failed{job_name=~\"nextcloud-db-backup-.*|harbor-db-backup-.*\"})"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [0]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "Weekly Postgres DB backup CronJob failed"
      description = "kube_job_status_failed is 1 for a Job matching nextcloud-db-backup-* or harbor-db-backup-* - the weekly pg_dump->S3 backup did not complete. Check `kubectl get jobs -n nextcloud-fastnetserv` / `-n harbor` and the pod logs."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }

  # AWX's weekly database dump (k8s-vms-daniele, namespace awx). Unlike the rule
  # above this does not look at failed Job objects: a failed Job lingers after a
  # later success (failedJobsHistoryLimit) and would keep that alert firing, and
  # it says nothing about a CronJob that is suspended or no longer scheduled. The
  # dump failed silently for ~6 months (read-only root filesystem, fixed in
  # #2426) before anyone noticed. Weekly schedule plus two days of slack; it
  # clears itself after one successful run. no_data_state is Alerting because a
  # vanished CronJob series means the CronJob is gone; `for` rides out scrape gaps.
  rule {
    name           = "AwxBackupStale"
    condition      = "B"
    for            = "2h"
    no_data_state  = "Alerting"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "time() - max(kube_cronjob_status_last_successful_time{cluster=\"k8s-vms-daniele\",namespace=\"awx\",cronjob=\"awx-backup\"})"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [777600]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "AWX weekly database backup has not succeeded for over 9 days"
      description = "kube_cronjob_status_last_successful_time for the awx-backup CronJob (namespace awx, cluster k8s-vms-daniele) is older than 9 days, or the series is gone. The dump may be failing, or the CronJob is suspended/deleted. Check `kubectl get cronjob,jobs -n awx` and the pod logs of the latest awx-backup-* Job."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }
}

# ---------------------------------------------------------------------------
# Velero (kubenuc). Until now nothing watched the Schedules: Harbor and Jenkins
# had no Schedule at all and a failing Nextcloud backup would have gone
# unnoticed. Staleness is judged per schedule from
# velero_backup_last_successful_timestamp (series appears after the first
# success, so a schedule that never succeeds yields no data -> Alerting).
# Wrapped in last_over_time([2d]/[9d]) so the rules survive both Velero pod
# restarts (the gauge is in-memory and disappears until the next scheduled
# backup runs) and transient Alloy remote-write stalls without false NoData
# pages, while still alerting on time once age exceeds the threshold or if
# metrics stay absent past the lookback window.
# Thresholds: daily schedule + 2h slack; weekly schedules + 1.5 days slack.
# ---------------------------------------------------------------------------
resource "grafana_rule_group" "velero_backup_guard" {
  name             = "velero-backup-guard"
  folder_uid       = grafana_folder.alerting.uid
  interval_seconds = 300

  rule {
    name           = "VeleroNextcloudBackupStale"
    condition      = "B"
    for            = "30m"
    no_data_state  = "Alerting"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "time() - max by (schedule) (last_over_time(velero_backup_last_successful_timestamp{cluster=\"kubenuc\",schedule=\"schedule-fastnet-nextcloud\"}[2d]))"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [93600]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "Velero Nextcloud backup has not succeeded for over 26 hours"
      description = "velero_backup_last_successful_timestamp for schedule-fastnet-nextcloud (kubenuc) is older than 26h, or the series is gone. Check `velero backup get` and the velero/node-agent pod logs in namespace velero."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname", "schedule"]
    }
  }

  rule {
    name           = "VeleroWeeklyBackupStale"
    condition      = "B"
    for            = "30m"
    no_data_state  = "Alerting"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "time() - max by (schedule) (last_over_time(velero_backup_last_successful_timestamp{cluster=\"kubenuc\",schedule=~\"schedule-harbor|schedule-jenkins\"}[9d]))"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [734400]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "Velero weekly backup (Harbor or Jenkins) has not succeeded for over 8.5 days"
      description = "velero_backup_last_successful_timestamp for schedule-harbor or schedule-jenkins (kubenuc) is older than 8.5 days, or the series is gone. Check `velero backup get` and the velero/node-agent pod logs in namespace velero."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname", "schedule"]
    }
  }

  rule {
    name           = "VeleroBackupFailed"
    condition      = "B"
    for            = "0s"
    no_data_state  = "OK"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId = "A"
        # One sum() per counter, each defaulted with `or vector(0)`: increase() drops __name__, so a
        # single `{__name__=~...}` selector inside increase() fails with "vector cannot contain metrics
        # with the same labelset" (and then fires through exec_err_state). Summing first removes the
        # per-schedule labels (ad-hoc backups have an empty `schedule` label), and `or vector(0)` keeps
        # the `+` from dropping the result when one counter has no series.
        # Known limit: a counter series that first appears already at 1 is not seen by increase().
        expr          = "(sum(increase(velero_backup_failure_total{cluster=\"kubenuc\"}[1h])) or vector(0)) + (sum(increase(velero_backup_partial_failure_total{cluster=\"kubenuc\"}[1h])) or vector(0)) + (sum(increase(velero_backup_validation_failure_total{cluster=\"kubenuc\"}[1h])) or vector(0))"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [0]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "A Velero backup failed or partially failed in the last hour"
      description = "velero_backup_failure_total or velero_backup_partial_failure_total increased on kubenuc. Run `velero backup describe <name> --details` / `velero backup logs <name>` (or check the node-agent pod logs for fs-backup errors)."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname", "schedule"]
    }
  }
}

# ---------------------------------------------------------------------------
# rabbit-01-psp is capped at 25 TB/month of physical-NIC bandwidth by its
# housing provider (see ansible/pve-host-netmon/). Tracks a trailing 30-day
# increase() (not calendar month-to-date — grafana_rule_group has no "now/M"
# calendar-alignment primitive) against 90% of the cap, the same "orange"
# tier used by the dashboard's gauge/stat panels. Evaluated hourly since a
# 30d range query on a slow-moving counter doesn't need 5m granularity;
# `for` is set to a few eval cycles so a single noisy evaluation can't fire
# it. Rolling 30d, not calendar month — see plan doc / PR description for
# why, and note it under-reads (fires late, not early) across any collector
# gap since increase() can't count samples that were never scraped.
# ---------------------------------------------------------------------------
resource "grafana_rule_group" "rabbit_netbw_quota_guard" {
  name             = "rabbit-netbw-quota-guard"
  folder_uid       = grafana_folder.alerting.uid
  interval_seconds = 3600

  rule {
    name           = "RabbitNetbwApproachingMonthlyQuota"
    condition      = "B"
    for            = "3h"
    no_data_state  = "NoData"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 2592000 # 30d
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "(sum(increase(node_network_receive_bytes_total{site=\"bgy\",device=\"eno1\",instance=\"rabbit-01-psp\"}[30d])) + sum(increase(node_network_transmit_bytes_total{site=\"bgy\",device=\"eno1\",instance=\"rabbit-01-psp\"}[30d]))) / 25000000000000.0 * 100"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [90]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "warning"
    }

    annotations = {
      summary     = "rabbit-01-psp is approaching its 25 TB/month bandwidth quota"
      description = "Trailing 30-day rx+tx on eno1 (site=bgy, instance=rabbit-01-psp) is above 90% of the 25 TB housing cap. This is a rolling 30-day window, not calendar month-to-date, and under-reads across any collector gap - check the 'rabbit-01-psp — Network Bandwidth' dashboard (proxmox folder, uid pve-rabbit-netbw) for the exact month-to-date figure before deciding whether to throttle or contact the provider."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }
}

# ---------------------------------------------------------------------------
# Graylog OTLP input certificate (CODE-100). The input stores an uploaded copy
# of its TLS certificate, so a renewal that fails silently leaves every log
# shipper (three Ansible-managed hosts and kubenuc) unable to ship once the
# served certificate expires. Renewal is automated (ansible/graylog-cert-renewal);
# these rules tell us if that chain breaks. Source: the `blackbox_tls` job in
# clusters/k8s-vms-daniele's grafana-alloy (blackbox `tcp_tls` module, TLS
# verification on), which emits probe_success and probe_ssl_earliest_cert_expiry.
#
# Why three rules, not one: certbot renews 30 days before expiry and the hook
# pushes within hours, so under 21 days left (warning) already means a renewal
# has been failing for over a week, and under 7 (critical) means act now. An
# already-expired or untrusted certificate fails the TLS handshake, which emits
# NO expiry metric at all, so the expiry rules cannot see it; the probe-failing
# rule does (probe_success is 0), and it also treats a probe that stops
# reporting as alerting (no_data_state = Alerting), because a blind monitor is
# the failure mode this whole guard exists to prevent. The two expiry rules use
# no_data_state = OK so a missing expiry metric does not double-fire next to it.
#
# Routing: per-rule notification_settings to the infra Slack contact point, same
# as the other guards here (see the note above on grafana_notification_policy).
# ---------------------------------------------------------------------------
resource "grafana_rule_group" "graylog_otlp_cert_guard" {
  name             = "graylog-otlp-cert-guard"
  folder_uid       = grafana_folder.alerting.uid
  interval_seconds = 300

  rule {
    name           = "GraylogOtlpCertExpiringSoon"
    condition      = "B"
    for            = "30m"
    no_data_state  = "OK"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "min((probe_ssl_earliest_cert_expiry{job=\"blackbox_tls\"} - time()) / 86400)"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "lt"
              params = [21]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "warning"
    }

    annotations = {
      summary     = "Graylog OTLP input certificate expires in under 21 days"
      description = "The certificate served on the Graylog OTLP gRPC input has less than 21 days left. certbot should have renewed it at 30 days and the deploy hook pushed it into the input, so the renewal or the push has been failing for over a week. See the Confluence runbook 'Graylog log shipping and OTLP cert renewal runbook' (IT space): check what the input actually serves with openssl s_client against the OTLP port, then the certbot deploy hooks on the Graylog LXC (push-cert-to-graylog.sh, restart-graylog.sh) and `certbot renew --cert-name <name> --force-renewal --new-key`."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }

  rule {
    name           = "GraylogOtlpCertExpiryCritical"
    condition      = "B"
    for            = "10m"
    no_data_state  = "OK"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "min((probe_ssl_earliest_cert_expiry{job=\"blackbox_tls\"} - time()) / 86400)"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "lt"
              params = [7]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "Graylog OTLP input certificate expires in under 7 days"
      description = "The certificate served on the Graylog OTLP gRPC input has less than 7 days left. Once it expires every log shipper (the Ansible-managed hosts and kubenuc) fails its TLS handshake and ships nothing. See the Confluence runbook 'Graylog log shipping and OTLP cert renewal runbook' (IT space): check what the input actually serves with openssl s_client against the OTLP port, then the certbot deploy hooks on the Graylog LXC (push-cert-to-graylog.sh, restart-graylog.sh) and `certbot renew --cert-name <name> --force-renewal --new-key`."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }

  rule {
    name           = "GraylogOtlpProbeFailing"
    condition      = "B"
    for            = "10m"
    no_data_state  = "Alerting"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "min(probe_success{job=\"blackbox_tls\"})"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "lt"
              params = [1]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "Graylog OTLP certificate probe is failing or has stopped reporting"
      description = "probe_success for the blackbox_tls job has been 0 for 10 minutes, or the series stopped reporting. A failed TLS handshake (expired or untrusted certificate, port unreachable, Graylog down) fails the probe and emits no expiry metric, so this rule is the one that catches an already-expired certificate. If the series is simply absent, check the blackbox exporter and the grafana-alloy pods on k8s-vms-daniele and that the GRAYLOG_OTLP_HOST cluster variable is set. See the Confluence runbook 'Graylog log shipping and OTLP cert renewal runbook' (IT space): check what the input actually serves with openssl s_client against the OTLP port, then the certbot deploy hooks on the Graylog LXC (push-cert-to-graylog.sh, restart-graylog.sh) and `certbot renew --cert-name <name> --force-renewal --new-key`."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }
}

# ---------------------------------------------------------------------------
# Harbor reachability through Pangolin Cloud. Harbor is published via Pangolin
# Cloud (Newt on kubenuc); Pangolin's own target health check is TCP-only, so a
# Harbor 5xx (the 2026-12-20 "Internal Server Error") never marks the target
# unhealthy. This rule is the end-to-end signal: the blackbox `http_2xx` job in
# clusters/k8s-vms-daniele's grafana-alloy probes Harbor's /api/v2.0/ping from
# outside kubenuc (label service="harbor"). A probe that stops reporting also
# alerts (no_data_state = Alerting): a blind monitor is the failure to avoid.
# Routing: per-rule notification_settings to the infra Slack contact point.
# ---------------------------------------------------------------------------
resource "grafana_rule_group" "harbor_external_guard" {
  name             = "harbor-external-guard"
  folder_uid       = grafana_folder.alerting.uid
  interval_seconds = 60

  rule {
    name           = "HarborExternalProbeFailing"
    condition      = "B"
    for            = "5m"
    no_data_state  = "Alerting"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 300
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "min(probe_success{job=\"blackbox\", service=\"harbor\"})"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "lt"
              params = [1]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      severity = "critical"
    }

    annotations = {
      summary     = "Harbor is failing its external probe (or the probe stopped reporting)"
      description = "probe_success{job=\"blackbox\", service=\"harbor\"} has been 0 for 5 minutes, or the series stopped reporting. The probe runs from k8s-vms-daniele against Harbor's /api/v2.0/ping through Pangolin Cloud, so it fails on a Harbor 5xx, a Pangolin/Newt outage or a TLS problem. Check in order: Pangolin Cloud site and target state (pangolin-cloud MCP: org_by_orgId_sites, org_by_orgId_public_resources), the harbor pods and haproxy-ingress on kubenuc, then Graylog. If the series is simply absent, check the blackbox exporter and the grafana-alloy pods on k8s-vms-daniele and that HARBOR_HOST is set in that cluster's cluster-vars."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname"]
    }
  }
}

# ---------------------------------------------------------------------------
# Flux CD freshness guard (CODE-163) for kubenuc and k8s-vms-daniele.
#
# Neither cluster runs Prometheus Operator (no PrometheusRule CRD), and both
# ship metrics through Grafana Alloy to Grafana Cloud Mimir. Legacy
# gotk_reconcile_condition was deprecated/removed in Flux 2.x, and both
# gotk_.* and flux-operator's flux_resource_info (126 kubenuc / 80
# k8s-vms-daniele series) are dropped by Alloy write_relabel_config to protect
# the 15,000 active-series cap (see terraform/CLAUDE.md).
#
# These rules therefore use controller_runtime_reconcile_total, already live
# for both clusters in Grafana Cloud (0 new active series):
#   - Flux*GitRepositoryStalled (critical, no_data_state = Alerting): fires
#     when GitRepository reconciliation has zero non-error completions over
#     the trailing 1h for 15m (or stops reporting altogether). Catches stuck,
#     failing, or suspended source sync and dead source-controller/Alloy.
#     Separate rules per cluster so a single silent cluster always triggers
#     NoData instead of vanishing behind a sibling cluster's series.
#   - Flux*ReconcileErrorsSustained (warning, no_data_state = OK): fires when
#     any gitrepository/kustomization/helmrelease error occurs within the
#     rolling 20m window continuously for 1h (level-based, so it stays active
#     until resolved rather than firing once on an edge event). A 20m window
#     avoids jitter dips on 15m-interval resources while letting brief blips
#     clear long before the 1h `for` elapses.
#
# Known limits (tracked as follow-up on CODE-163):
#   - controller_runtime_reconcile_total aggregates all GitRepository objects
#     in the controller (result!="error" includes requeue_after), so the
#     stalled rule detects a stalled controller or missing scrapes rather
#     than a single stale/suspended Kustomization or a second GitRepository.
#     Closing that gap needs flux_resource_info (scoped to core flux-system
#     objects) after live label and series-headroom verification.
#   - The sustained-error warning rule can miss or reset on HelmRelease
#     Stalled conditions, dependsOn-waiting Kustomizations, or resources with
#     reconciliation intervals >20m without a shorter retryInterval.
#   - k3s-rabbit and oc-ampere have no in-cluster metrics/alerting stack (no
#     Grafana Alloy / Prometheus), so neither cluster is covered here.
#
# Routing: per-rule notification_settings to the infra Slack contact point,
# matching the other rule groups in this file.
# ---------------------------------------------------------------------------
resource "grafana_rule_group" "flux_freshness_guard" {
  name             = "flux-freshness-guard"
  folder_uid       = grafana_folder.alerting.uid
  interval_seconds = 300

  rule {
    name           = "FluxKubenucGitRepositoryStalled"
    condition      = "B"
    for            = "15m"
    no_data_state  = "Alerting"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 3600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "sum(increase(controller_runtime_reconcile_total{cluster=\"kubenuc\",namespace=\"flux-system\",controller=\"gitrepository\",result!=\"error\"}[1h]))"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "lt"
              params = [1]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      cluster  = "kubenuc"
      severity = "critical"
    }

    annotations = {
      summary     = "Flux GitRepository reconciliation has stalled on kubenuc"
      description = "Zero non-error reconciles for controller=gitrepository in flux-system on kubenuc over the last 1h (sustained for 15m), or the metric stopped reporting. This aggregates all GitRepository objects (result!=\"error\" includes requeue_after), so it detects a stalled controller or missing scrapes rather than a single stale/suspended Kustomization or a second GitRepository. Check `flux get sources git -n flux-system`, `flux get kustomizations -n flux-system`, and the source-controller and grafana-alloy pods on kubenuc."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname", "cluster"]
    }
  }

  rule {
    name           = "FluxKubenucReconcileErrorsSustained"
    condition      = "B"
    for            = "1h"
    no_data_state  = "OK"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 1200
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "sum(increase(controller_runtime_reconcile_total{cluster=\"kubenuc\",namespace=\"flux-system\",controller=~\"gitrepository|kustomization|helmrelease\",result=\"error\"}[20m]))"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [0]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      cluster  = "kubenuc"
      severity = "warning"
    }

    annotations = {
      summary     = "Flux controllers on kubenuc have sustained reconciliation errors for over 1h"
      description = "controller_runtime_reconcile_total{cluster=\"kubenuc\",namespace=\"flux-system\",controller=~\"gitrepository|kustomization|helmrelease\",result=\"error\"} has been non-zero within the trailing 20m window continuously for 1h. Unlike Flux Slack event alerts, this stays firing until resolved. Note: HelmRelease Stalled, dependsOn-waiting Kustomizations, and >20m intervals without a shorter retryInterval can miss or reset this rule. Check `flux get all -A` and `kubectl -n flux-system get gitrepositories,kustomizations` on kubenuc."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname", "cluster"]
    }
  }

  rule {
    name           = "FluxK8sVmsGitRepositoryStalled"
    condition      = "B"
    for            = "15m"
    no_data_state  = "Alerting"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 3600
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "sum(increase(controller_runtime_reconcile_total{cluster=\"k8s-vms-daniele\",namespace=\"flux-system\",controller=\"gitrepository\",result!=\"error\"}[1h]))"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "lt"
              params = [1]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      cluster  = "k8s-vms-daniele"
      severity = "critical"
    }

    annotations = {
      summary     = "Flux GitRepository reconciliation has stalled on k8s-vms-daniele"
      description = "Zero non-error reconciles for controller=gitrepository in flux-system on k8s-vms-daniele over the last 1h (sustained for 15m), or the metric stopped reporting. This aggregates all GitRepository objects (result!=\"error\" includes requeue_after), so it detects a stalled controller or missing scrapes rather than a single stale/suspended Kustomization or a second GitRepository. Check `flux get sources git -n flux-system`, `flux get kustomizations -n flux-system`, and the source-controller and grafana-alloy pods on k8s-vms-daniele."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname", "cluster"]
    }
  }

  rule {
    name           = "FluxK8sVmsReconcileErrorsSustained"
    condition      = "B"
    for            = "1h"
    no_data_state  = "OK"
    exec_err_state = "Alerting"

    data {
      ref_id = "A"

      relative_time_range {
        from = 1200
        to   = 0
      }

      datasource_uid = "grafanacloud-prom"
      model = jsonencode({
        refId         = "A"
        expr          = "sum(increase(controller_runtime_reconcile_total{cluster=\"k8s-vms-daniele\",namespace=\"flux-system\",controller=~\"gitrepository|kustomization|helmrelease\",result=\"error\"}[20m]))"
        instant       = true
        range         = false
        intervalMs    = 1000
        maxDataPoints = 43200
      })
    }

    data {
      ref_id = "B"

      relative_time_range {
        from = 0
        to   = 0
      }

      datasource_uid = "-100"
      model = jsonencode({
        refId = "B"
        type  = "classic_conditions"
        datasource = {
          type = "__expr__"
          uid  = "-100"
        }
        conditions = [
          {
            evaluator = {
              type   = "gt"
              params = [0]
            }
            operator = {
              type = "and"
            }
            query = {
              params = ["A"]
            }
            reducer = {
              type   = "last"
              params = []
            }
            type = "query"
          }
        ]
      })
    }

    labels = {
      cluster  = "k8s-vms-daniele"
      severity = "warning"
    }

    annotations = {
      summary     = "Flux controllers on k8s-vms-daniele have sustained reconciliation errors for over 1h"
      description = "controller_runtime_reconcile_total{cluster=\"k8s-vms-daniele\",namespace=\"flux-system\",controller=~\"gitrepository|kustomization|helmrelease\",result=\"error\"} has been non-zero within the trailing 20m window continuously for 1h. Unlike Flux Slack event alerts, this stays firing until resolved. Note: HelmRelease Stalled, dependsOn-waiting Kustomizations, and >20m intervals without a shorter retryInterval can miss or reset this rule. Check `flux get all -A` and `kubectl -n flux-system get gitrepositories,kustomizations` on k8s-vms-daniele."
    }

    notification_settings {
      contact_point = grafana_apps_notifications_receiver_v1beta1.infra_slack.spec.title
      group_by      = ["alertname", "cluster"]
    }
  }
}
