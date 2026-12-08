# Исходящая почта, когда хостинг закрывает порт 25

Дата: 2026-12-08. Статус: проверено живой отправкой.

## Симптом

`POST /api/v1/auth/email/request` и форма входа кабинета отвечают успехом, но
письмо не приходит. В очереди MTA лежат сообщения:

```text
mailq
  <support@...>  user@...
```

В журнале Exim:

```text
SMTP timeout after initial connection: Connection timed out
```

Проверка с хоста подтверждает: TCP 25 до MX получателя не открывается. Это
блокировка исходящего порта 25 у хостинга, а не ошибка кабинета: SMTP-сервер
принимает письмо в очередь и честно отвечает об успехе приёма.

## Решение

Отправлять через SOCKS5-туннель на хост, у которого исходящий 25 открыт.

1. На хосте с открытым 25 поднять SSH-SOCKS, слушающий только loopback:

   ```ini
   [Unit]
   Description=SOCKS5 for outbound SMTP
   After=network-online.target

   [Service]
   ExecStart=/usr/bin/ssh -N -D 127.0.0.1:11080 -i /root/.ssh/<key> \
     -o BatchMode=yes -o ExitOnForwardFailure=yes \
     -o ServerAliveInterval=30 -o StrictHostKeyChecking=accept-new <user>@<host>
   Restart=always
   ```

   Порт 1080 может быть занят docker-proxy — проверять `ss -ltnp`.

2. В Exim на хосте кабинета включить прокси в транспорте `remote_smtp`:

   ```text
   remote_smtp:
     driver = smtp
     socks_proxy = 127.0.0.1 port=11080
   ```

   `port=` — отдельная опция. Запись `127.0.0.1:11080` Exim читает как два
   прокси-спецификатора, и соединение падает с `Permission denied`.

3. `update-exim4.conf && systemctl restart exim4`, затем `exim -qff` —
   очередь должна разойтись.

## Проверка

```bash
# SOCKS до MX руками
nc -X 5 -x 127.0.0.1:11080 mxs.mail.ru 25

# очередь и журнал
mailq
exigrep 'user@example.com' /var/log/exim4/mainlog | tail
```

Живой прогон 2026-12-08: код запрошен через `/api/v1/auth/email/request`,
письмо пришло на внешний ящик, `/verify` вернул сессию, `/me` — 200.

## Границы

- SOCKS слушает только `127.0.0.1`: наружу прокси не выставлен.
- Ключ SSH и адреса хостов в репозиторий не попадают.
- Это обход блокировки хостинга, а не замена нормальному SMTP-релею. Если
  появится Brevo API key, `MAIL_TRANSPORT=api` остаётся предпочтительнее:
  меньше движущихся частей.
