FROM python:3.12-slim AS app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BOT_DB_PATH=/data/bot.db \
    BOT_LOG_PATH=""

WORKDIR /app
COPY requirements.deploy.txt .
RUN --mount=type=secret,id=pip_ca \
    if [ -f /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi; \
    pip install --no-cache-dir -r requirements.deploy.txt && pip check \
    && groupadd --system --gid 10001 papa \
    && useradd --system --uid 10001 --gid papa --no-create-home papa \
    && install -d -o papa -g papa -m 0750 /data

COPY --chmod=0644 ai.py antiflood.py clock.py db.py economy.py games.py main.py moderation.py panel.py personality.py pranks.py progression.py quests.py ui.py welcome.py whisper.py ./
COPY --chmod=0644 config.example.py config.py
USER 10001:10001
CMD ["python", "main.py"]

FROM app AS test
COPY --chown=10001:10001 tests/ tests/
RUN python -m unittest discover -s tests -v

FROM app AS runtime
