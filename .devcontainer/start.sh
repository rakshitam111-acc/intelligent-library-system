#!/usr/bin/env bash
# Starts the full app in a GitHub Codespace. The sign-in key is new on every start and is never saved.
set -euo pipefail
export JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
echo "Vidyora is starting. Open the PORTS tab and click the globe next to port 8000."
exec python run.py
