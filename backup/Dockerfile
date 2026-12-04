# Backup service: the same Postgres version as `db`, so pg_dump/pg_restore match.
FROM postgres:16-alpine

COPY backup.sh /usr/local/bin/backup.sh
RUN sed -i 's/\r$//' /usr/local/bin/backup.sh && chmod +x /usr/local/bin/backup.sh

# Alive = the loop touched its heartbeat in the last 3 minutes.
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD find /backups/status/heartbeat -mmin -3 | grep -q . || exit 1

# Not the postgres entrypoint: this container runs no database.
ENTRYPOINT ["/usr/local/bin/backup.sh"]
CMD ["loop"]
