#!/usr/bin/env bash
set -euo pipefail
# Mock file watcher for /inbound/sftp/payroll_*.csv
test -f "/inbound/sftp/payroll_${BATCH_DATE:-20261226}.csv"
