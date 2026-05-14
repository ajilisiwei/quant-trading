#!/usr/bin/env bash
# 在 cron 容器里 ad-hoc 跑一个脚本（不影响 cron 排程，跑完即退）
#
# 用法：
#   ./docker/run-job.sh daily_signal_scan
#   ./docker/run-job.sh intraday_signal_scan --period 5min
#   ./docker/run-job.sh daily_report
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "用法: $0 <script_name> [args...]"
  echo "可用脚本:"
  echo "  daily_signal_scan / intraday_signal_scan / intraday_data_pipeline"
  echo "  eod_pipeline / eod_match / daily_report / account_report"
  echo "  signal_followup / period_report / ic_monthly"
  echo "  sector_flow_snapshot      （板块资金流快照入库）"
  echo "  sector_briefing_daily     （AI 板块每日简报 → 飞书）"
  echo "  market_brief_pipeline / market_brief_post_pipeline"
  exit 1
fi

script="$1"
shift

exec docker compose run --rm cron \
  python -m "scripts.${script}" "$@"
