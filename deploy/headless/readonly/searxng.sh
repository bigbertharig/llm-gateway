#!/bin/bash
# Run on the rig only when a private SearXNG endpoint is missing.
set -euo pipefail
image=searxng/searxng@sha256:98cd9865379b7e9140baffe5f2f6682a707ace5360c1f8dc4b47ae94f3790fa8
name=harness-searxng
if docker container inspect "$name" >/dev/null 2>&1; then
  echo "Existing container left intact"
  exit 0
fi
if [ -n "$(ss -H -ltn 'sport = :8888')" ]; then echo 'Port in use'; exit 1; fi
docker volume create harness-searxng-settings >/dev/null
docker run --rm --network none -v harness-searxng-settings:/etc/searxng --entrypoint sh "$image" -ec '
  if [ -f /etc/searxng/settings.yml ]; then exit 0; fi
  umask 077
  key=$(head -c 32 /dev/urandom | base64)
  cat > /etc/searxng/settings.yml <<EOF
use_default_settings:
  engines:
    keep_only:
      - google cse
      - wikipedia
      - bing
      - brave
server:
  secret_key: "$key"
  limiter: false
  image_proxy: false
search:
  formats: [html, json]
engines:
  - name: google cse
    disabled: false
  - name: bing
    disabled: false
  - name: brave
    disabled: false
EOF
  chown searxng:searxng /etc/searxng/settings.yml'
docker run -d --name "$name" --restart unless-stopped --cpus=1 --memory=768m \
  -e GRANIAN_WORKERS=1 -p 127.0.0.1:8888:8080 -v harness-searxng-settings:/etc/searxng \
  --log-opt max-size=2m --log-opt max-file=2 "$image" >/dev/null
