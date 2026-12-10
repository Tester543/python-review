# Запуск Python Review на VPS Beget

## 1. Выбери сервер

В панели Beget открой **Облако → Создать сервер**. Выбери Санкт-Петербург, фиксированную конфигурацию, публичный IPv4 и готовое решение **Docker**. В этом образе уже установлены Ubuntu 24.04 и Docker. [Тарифы Beget](https://beget.com/ru/vps) · [Образ Docker](https://beget.com/ru/cloud/marketplace/docker)

| Для чего | Конфигурация | Ориентир с IPv4 |
| --- | --- | --- |
| Сайт с проверкой Ruff и Word | 1 vCPU и 2 ГБ RAM | 17 + 5 = **22 ₽ в день** |
| Сайт и первый тест Qwen на CPU | 8 vCPU и 16 ГБ RAM | 183 + 5 = **188 ₽ в день** |

Цены сверены 9 декабря 2026 года. Если панель показывает до **200 ₽ в день** за сервер с IPv4, для прогона Qwen можно сразу взять вариант на 16 ГБ. Если лимит строго **183 ₽ с IPv4**, для начала подойдёт вариант на 2 ГБ. Проверь строку **«Итого»** перед созданием. Когда тестовый VPS больше не нужен, сохрани результаты и проверь в панели, какие услуги продолжают тарифицироваться. [Правила оплаты](https://beget.com/ru/kb/manual/virtual-servers)

## 2. Перенеси проект и открой сайт

Скачай архив проекта в **Загрузки**. В PowerShell подставь IPv4 из панели Beget и выполни команды. Если архив сохранился под другим именем, поправь путь.

```powershell
$vps = "IP_ИЗ_ПАНЕЛИ"
scp "$env:USERPROFILE\Downloads\Python-Review-MVP.zip" "root@${vps}:/root/"
ssh -o ExitOnForwardFailure=yes -L 127.0.0.1:8080:127.0.0.1:8000 "root@${vps}"
```

После входа команды выполняются **на сервере**.

```bash
apt-get update
apt-get install -y unzip
unzip ~/Python-Review-MVP.zip -d "$HOME"
cd ~/Python-Review-MVP
docker build -t python-review-mvp .
docker run -d --name python-review-mvp --restart unless-stopped \
  -p 127.0.0.1:8000:8000 python-review-mvp
curl -fsS http://127.0.0.1:8000/healthz
```

Когда ответ будет `{"status":"ok"}`, оставь окно SSH открытым и открой на ноутбуке [приложение через туннель](http://127.0.0.1:8080/). Загрузи `examples/orders.py` через **«Выбрать файлы»**, запусти проверку и скачай Word. Контейнер работает на VPS, а туннель даёт доступ к нему с ноутбука. GitHub можно подключить после этого прогона.

## 3. Подключи Qwen на сервере с 16 ГБ

На новом сервере вместо блока запуска из шага 2 можно сразу использовать команды ниже. Если текущий контейнер `python-review-mvp` уже запущен по шагу 2, останови его командой `docker stop python-review-mvp`, чтобы освободить порт 8000. Первый запуск скачает образ Ollama и около 9 ГБ весов. Ollama доступна по внутренней сети Compose. [Ollama на CPU](https://docs.ollama.com/docker) · [Тег Qwen 14B Q4_K_M](https://ollama.com/library/qwen2.5-coder:14b-instruct-q4_K_M)

```bash
docker compose up -d ollama
docker compose exec -T ollama ollama list
```

Когда появилась таблица моделей, загрузи Qwen и запусти приложение.

```bash
docker compose exec -T ollama ollama pull qwen2.5-coder:14b-instruct-q4_K_M
docker compose up --build -d app
curl -fsS http://127.0.0.1:8000/healthz
```

В приложении через туннель загрузи `examples/model-check.py`. Проверь, что в отчёте есть диапазон проверки Qwen и модель может отметить деление на ноль в строке 3. Скачай Word и сверь охват. Ruff проверяет файлы целиком. Qwen получает до трёх фрагментов на файл, поэтому для длинного исходника в отчёте перечислены фактически проверенные диапазоны.

## 4. Когда нужна ссылка для преподавателя

Направь A-запись своего домена на IPv4 сервера и открой порты 80 и 443. Для первого показа можно использовать поддомен [sslip.io](https://sslip.io/), который указывает на IPv4 в своём имени.

В каталоге проекта подставь адрес сайта вместо `review.example.ru` и запусти Caddy. Он получит и будет продлевать сертификат. [Автоматический HTTPS в Caddy](https://caddyserver.com/docs/automatic-https)

```bash
printf '%s\n' 'REVIEW_HOST=review.example.ru' > .env.public
docker compose --env-file .env.public --profile public up -d caddy
docker compose --env-file .env.public --profile public logs --tail 20 caddy
```

Открой HTTPS-адрес из обычного браузера и проверь загрузку, появление этапов и скачивание Word. Caddy принимает публичные запросы. Приложение и Ollama связаны через сеть Compose. [Настройка передачи этапов в Caddy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)
