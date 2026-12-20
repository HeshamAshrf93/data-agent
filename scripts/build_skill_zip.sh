#!/usr/bin/env bash
# Builds dist/data-agent-skill.zip: SKILL.md + the full project code (no secrets, no .git).
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist/data-agent && mkdir -p dist/data-agent
cp skill/data-agent/SKILL.md LICENSE COMMERCIAL-LICENSE.md README.md requirements.txt docker-compose.yml .env.example dist/data-agent/
cp -r agent app domains evals tests .streamlit dist/data-agent/
find dist/data-agent -name '__pycache__' -prune -exec rm -rf {} +
(cd dist && rm -f data-agent-skill.zip && zip -qr data-agent-skill.zip data-agent)
echo "dist/data-agent-skill.zip"
