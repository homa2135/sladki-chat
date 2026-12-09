#!/usr/bin/env bash
set +x
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if ! docker compose version >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    printf '%s\n' 'Нужен запущенный Docker с Compose v2 и доступ к нему.' >&2
    exit 1
fi

if [[ ! -e .env && ! -L .env && -z ${TELEGRAM_BOT_TOKEN:-} ]]; then
    if [[ ! -t 0 ]]; then
        printf '%s\n' 'Задайте TELEGRAM_BOT_TOKEN в переменных среды или в .env.' >&2
        exit 1
    fi
    IFS= read -rsp 'Новый токен от BotFather: ' token
    printf '\n'
    if [[ ! $token =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]]; then
        printf '%s\n' 'Проверьте формат токена.' >&2
        exit 1
    fi
    (umask 077; set -o noclobber; printf 'TELEGRAM_BOT_TOKEN=%s\n' "$token" > .env)
    unset token
fi

docker compose up -d --build
docker compose ps
printf '%s\n' 'Проверка подключения: docker compose logs -f bot'
