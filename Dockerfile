FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    groupadd --system --gid 10001 vmid && useradd --system --uid 10001 --gid vmid --home-dir /app vmid
COPY --chown=10001:10001 manage.py /app/manage.py
COPY --chown=10001:10001 ucncloud/ /app/ucncloud/
COPY --chown=10001:10001 registry/ /app/registry/
COPY --chown=10001:10001 deploy/entrypoint.sh /app/deploy/entrypoint.sh
RUN mkdir -p /app/staticfiles && chown -R 10001:10001 /app/staticfiles && chmod +x /app/deploy/entrypoint.sh
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["/app/deploy/entrypoint.sh"]
CMD ["gunicorn", "ucncloud.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "60", "--access-logfile", "-", "--access-logformat", "%(h)s %(m)s %(U)s %(s)s %(L)s"]
