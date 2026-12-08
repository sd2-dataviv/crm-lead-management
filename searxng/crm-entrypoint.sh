#!/bin/sh
# SearXNG refuses to start with the placeholder secret. Unless one is given,
# make a fresh one at each start: this instance is internal-only and keeps no
# sessions or cookies anyone relies on.
if [ -z "${SEARXNG_SECRET:-}" ]; then
    SEARXNG_SECRET=$(head -c 32 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9')
    export SEARXNG_SECRET
fi
exec /usr/local/searxng/entrypoint.sh "$@"
