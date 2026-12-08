# Self-hosted web search for the Lead Finder (SearXNG). Internal only: it
# publishes no port, and only the CRM's API calls it, by service name.
#
# Pinned to a known-good release; bump the tag deliberately and re-run the
# Lead Finder tests and a live search.
FROM searxng/searxng:2026.12.6-410179429

# Our settings live outside /etc/searxng, which the image declares a volume:
# a file copied there could be hidden by an old volume after a rebuild.
COPY settings.yml /usr/local/searxng/crm-settings.yml
COPY crm-entrypoint.sh /usr/local/searxng/crm-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/searxng/crm-entrypoint.sh
ENV SEARXNG_SETTINGS_PATH=/usr/local/searxng/crm-settings.yml

ENTRYPOINT ["/bin/sh", "/usr/local/searxng/crm-entrypoint.sh"]
