# Ревью Python в VS Code, GitHub и на хостинге

## 1. Запуск на ноутбуке

1. Открой в VS Code через **Файл → Открыть папку** каталог **Python-Review-MVP**, где лежат `run.bat` и `requirements.txt`. Если используешь ZIP, сначала распакуй его.
2. Нажми **Ctrl+Shift+B**. Если VS Code спросит о доверии к папке, подтверди его для этого проекта. Команда **«Запустить Ревью Python»** откроет терминал, создаст `.venv` и при первом запуске скачает Python-пакеты. Для этого нужен Python 3.12. Скрипт также умеет использовать Python из Anaconda.
3. Дождись строки `Uvicorn running on http://127.0.0.1:8000` и открой [приложение](http://127.0.0.1:8000/). Нажми **«Выбрать файлы»**, выбери свой файл или `examples/orders.py`, затем нажми **«Проверить код»**. Можно загрузить `.py` и `.ipynb` и скачать один Word-отчёт по всем файлам. Лимит — 256 КиБ на файл. Если ноутбук больше из-за сохранённых результатов, очисти вывод ячеек и сохрани копию для проверки.

В терминале VS Code ту же задачу запускает команда `.\run.bat`. Адрес `127.0.0.1` доступен на этом компьютере, пока работает сервер. Остановить его можно сочетанием **Ctrl+C** в терминале. Если адрес отказывается открываться, посмотри последнее сообщение в терминале. При ошибке занятого порта останови свой предыдущий запуск перед повторной попыткой.

Для ручного запуска из PowerShell создай окружение и запусти сервер из папки проекта.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Для локальных автотестов используй то же окружение.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

## 2. Репозиторий GitHub

Проверь команду `git --version` в новом терминале VS Code. Если команда недоступна, установи [Git для Windows](https://git-scm.com/install/windows), затем перезапусти VS Code.

Если создаёшь свою копию, открой на GitHub пустой **Private**-репозиторий `python-review`. Оставь поля добавления README, лицензии и `.gitignore` пустыми. В терминале VS Code, открытом в папке проекта, выполни команды ниже. Замени `USERNAME` на своё имя на GitHub. [Инструкция GitHub](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github)

```powershell
git init -b main
git add .
git commit -m "Initial Python Review"
git remote add origin https://github.com/USERNAME/python-review.git
git push -u origin main
```

Если Git попросит имя и почту для коммита, задай их через `git config user.name "Имя"` и `git config user.email "почта"`, затем повтори коммит. При первом `push` Git может открыть окно входа в GitHub. Локальная папка `.venv` исключена через `.gitignore`.

После отправки открой вкладку **Actions**. Задача **Python Review** прогонит тесты на Linux, соберёт контейнер и проверит загрузку и скачивание Word из запущенного образа.

## 3. Размещение на Render

Текущая версия работает без Qwen. Один сервис запускает Python-бэкенд с анализатором, отдаёт веб-страницу и принимает файлы по тому же адресу.

1. В [панели Render](https://dashboard.render.com/) выбери **New → Web Service**, подключи GitHub и выбери `python-review`.
2. Выбери ветку **main** и среду **Docker**. Поле **Root Directory** оставь пустым. Render сам соберёт `Dockerfile` в корне. Путь **Health Check Path** в расширенных настройках — `/healthz`. [Настройка Docker на Render](https://render.com/docs/docker)
3. Для демонстрации подойдёт **Free**. Сервис засыпает после 15 минут без запросов и обычно просыпается примерно за минуту. Если нужна готовность без ожидания пробуждения, выбери платный тариф сервиса. [Условия бесплатного тарифа](https://render.com/docs/free) · [Тарифы](https://render.com/pricing)
4. Нажми **Deploy Web Service**. Когда сервис станет **Live**, открой выданный HTTPS-адрес `onrender.com` и загрузи `examples/orders.py` через **«Выбрать файлы»**. При включённом автодеплое следующий `git push` в `main` обновит сайт. [Документация веб-сервисов](https://render.com/docs/web-services)

Ссылка `onrender.com` доступна другим пользователям. Для показа подойдут учебные файлы. Когда понадобится подключить Qwen, объём памяти хостинга нужно будет подобрать под модель.

## 4. VPS с оплатой в рублях

[Варианты аренды и инструкции для Docker и домена](docs/hosting.md).
