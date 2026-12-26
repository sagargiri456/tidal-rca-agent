#!/usr/bin/env bash
set -euo pipefail
# Mock SFTP payroll CSV loader
ls -la "/inbound/sftp/payroll_${BATCH_DATE:-20261226}.csv"
