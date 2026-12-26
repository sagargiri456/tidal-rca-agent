#!/usr/bin/env bash
set -euo pipefail
# Mock Clearing API export using service bearer token
curl -fsS -H "Authorization: Bearer ${CLEARING_TOKEN}" https://clearing.internal/v2/export
