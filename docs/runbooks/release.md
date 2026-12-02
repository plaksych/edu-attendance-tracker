# Выпуск и откат

## Первый тест на ВМ ЛГТУ

На Ubuntu 24.04 с Python 3.11+, Docker и Compose v2 из клона `production`:

```sh
./deploy check
./deploy --preview install --model-file /абсолютный/путь/yolov8n.pt
./deploy --preview doctor
```

Для загрузки весов по манифесту вместо `--model-file` используйте `--fetch-model`.
Установщик собирает образы из текущего коммита, запускает PostgreSQL, хранилище,
API и фронтенд, применяет миграции и предлагает создать администратора. Для
первой сборки нужен доступ к реестрам образов и пакетам. При необходимости
установщик добавит Buildx из настроенного репозитория apt. Тест использует свои
тома и настройки в `/etc/attendance-lgtu/preview`, сам создаёт локальный
сертификат и слушает только `127.0.0.1:18443`. Для этого режима допуск релиза,
университетский DNS и настройки камер не требуются.

Если ВМ выходит в интернет через прокси, настройте прокси службы Docker для
загрузки базовых образов. Перед повторным запуском экспортируйте `http_proxy`
и `https_proxy` в SSH-сессии. Установщик передаст их сборке для загрузки
пакетов.

На своём компьютере откройте туннель, затем зайдите на `https://localhost:18443`:

```sh
ssh -N -L 18443:127.0.0.1:18443 USER@VM
```

Браузер покажет предупреждение о самоподписанном сертификате. Для проверки через
`curl` скопируйте публичный сертификат из
`/etc/attendance-lgtu/preview/fullchain.pem` и передайте его через
`curl --cacert fullchain.pem https://localhost:18443/health/ready`.
На ВМ `./deploy --preview stop` остановит тестовые контейнеры с сохранением
томов, а `./deploy --preview run` запустит их снова без повторной установки.

## Автообновление на ВМ ЛГТУ

Таймер на ВМ каждые пять минут проверяет ветку `production` исходящим
запросом к GitHub. Доступ к ВМ из интернета для этого не нужен. Выберите
режим по команде, которой изначально устанавливали приложение:

| Установка на ВМ | Режим | Что применяется |
|---|---|---|
| `./deploy --preview install` | `preview` | Свежий коммит ветки `production`; Docker-образы собираются на ВМ |
| `./deploy install` | `production` | SHA из согласованного допуска; ВМ использует утверждённые Docker-образы по digest |

Один раз на ВМ из клона с этими файлами выполните:

```sh
MODE=preview                  # для ./deploy install используйте MODE=production
sudo install -d -m 0755 /usr/local/lib/attendance-lgtu
sudo install -m 0644 scripts/ops/lgtu_update.py /usr/local/lib/attendance-lgtu/
sudo install -m 0644 scripts/ops/systemd/attendance-update@.service \
  scripts/ops/systemd/attendance-update@.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now "attendance-update@$MODE.timer"
sudo systemctl start "attendance-update@$MODE.service"
```

Таймер использует отдельный каталог Git в `/var/lib/attendance-update-<режим>`.
Служба управляет Docker от root. Автосборку preview включайте на выделенной
тестовой ВМ с записью в `production` только у доверенных сопровождающих.
Команды `./deploy status` и `./deploy doctor` из обновлённого клона выбирают
установленный комплект по SHA. Для тестовой установки добавьте `--preview`.

Если нужен прокси, задайте `https_proxy`, `http_proxy` и при необходимости
`no_proxy` в root-only файле `/etc/attendance-lgtu/update-<режим>.env`
(права `0600`). Git и, для preview, источники пакетов должны быть доступны
из ВМ. Для загрузки образов также настройте прокси самого Docker. Для
закрытого репозитория понадобится Git-учётная запись с доступом на чтение,
доступная фоновой службе от root без интерактивного входа.

Штатный режим читает `/etc/attendance-lgtu/approved-release.json`. Чтобы
публиковать допуск удалённо, задайте `ATTENDANCE_APPROVAL_URL=https://…` в
`/etc/attendance-lgtu/update-production.env`. Укажите доверенный частный
HTTPS-адрес, который отдаёт согласованный JSON напрямую. Если адрес требует
Bearer-аутентификацию, сохраните токен в `/etc/attendance-lgtu/approval-token`
с правами `0600`, владелец root. Публикуйте JSON после review и резервной
копии по регламенту ниже. Образы PostgreSQL и MinIO в штатном режиме
обновляются в отдельное окно обслуживания.

На ВМ журнал показывает SHA, ход сборки, миграции и проверку запуска:

```sh
sudo systemctl list-timers 'attendance-update@*.timer'
sudo journalctl -u "attendance-update@$MODE.service" -n 100 --no-pager
sudo systemctl status "attendance-update@$MODE.service"
```

После успешного прогона служба возвращается в `inactive (dead)`, а результат
остаётся в журнале.

Для проверки из дома создайте fine-grained GitHub token для этого репозитория
с правом **Commit statuses: Read and write**. Сохраните его в
`/etc/attendance-lgtu/preview/github-status-token` для preview или в
`/etc/attendance-lgtu/github-status-token` для production. Владелец файла
root, права `0600`. У коммита появится статус `lgtu/preview` или
`lgtu/production`. Статус успеха выставляется после запуска контейнеров,
проверки HTTPS, фронтенда, `/health/ready` и отказа в доступе к API без
авторизации. В GitHub передаётся только итог; подробности остаются в journal.
Если ВМ недоступна или проверка Git не дошла до конкретного SHA, нового
статуса на GitHub может не быть.

Сборка и проверка образов проходят до остановки приложения. На время миграции
и запуска возможна пауза. После начала миграции система при сбое повторит
попытку для того же SHA. Если потребуется ручное восстановление, сначала
остановите таймер командой
`sudo systemctl disable --now "attendance-update@$MODE.timer"` и дождитесь
выхода службы. Далее примените регламент отката с учётом текущей схемы.
Архивы релизов и образы накапливаются на ВМ; следите за местом на диске.

## Штатная установка и камеры

1. Выполните `./deploy prepare --model-file /абсолютный/путь/yolov8n.pt`.
2. Узнайте внутренний IPv4 ВМ через `ip -br -4 addr`. Попросите ИТ создать два
   имени в университетском DNS, для приложения и медиа, с A-записями на этот IP.
   Проверьте каждое имя на ВМ через `getent ahostsv4 ИМЯ`.
3. Получите сертификат с обоими именами в SAN. Разместите полученные файлы:

   ```sh
   sudo install -m 0644 fullchain.pem /etc/attendance-lgtu/fullchain.pem
   sudo install -m 0600 privkey.pem /etc/attendance-lgtu/privkey.pem
   ```

   Если сертификат выдан университетским УЦ, его корневой сертификат должен быть
   доверенным на ВМ и на компьютерах пользователей.
4. Разместите согласованный `approved-release.json` для текущего SHA в
   `/etc/attendance-lgtu`. Запустите `./deploy install` и укажите IP ВМ и
   два DNS-имени. Затем выполните `./deploy doctor`.
5. Когда будут известны адреса камер, выполните
   `./deploy camera-network --cidrs 10.1.2.3/32,10.1.2.4/32` с полным
   списком разрешённых IP или выделенных подсетей. Команда обновит конфигурацию
   API и запустит службу захвата, поэтому возможна краткая пауза HTTPS.
   Затем выполните `./deploy camera` для каждой камеры или добавьте её через
   интерфейс. RTSP-адрес вводится отдельно от списка подсетей.

## До допуска

1. Зафиксировать commit SHA, успешный CI run, container artifacts/SBOM, reviewed digests.
2. Пройти native/production-like сценарий и полный restore drill в отдельной среде.
3. Проверить schema/API/worker compatibility, лицензии, vulnerabilities, модель, TLS SAN, CSP,
   storage support и IAM. Непройденный пункт блокирует promotion.
4. Владелец GitHub настраивает required status checks, запрет force-push, review/CODEOWNERS
   operational файлов, protected environments `production` и `github-pages` с required reviewers,
   prevent self-review и разрешёнными ветками main/production. Здесь эти настройки НЕ применялись.

GitHub Actions при push в `production` или `main` не подключается к ВМ. Таймер
в режиме preview видит изменения `production` при следующем опросе. `ci.yml` только проверяет и
сохраняет артефакты. `pages.yml` запускается вручную, повторяет CI на той же ревизии и публикует
тот же demo artifact после environment approval. `PAGES_ENABLED` должен быть `true`;
иначе deploy job skipped, CI build artifacts остаются доступны. Pages владелец включает вручную
в Settings; `PAGES_ADMIN_TOKEN` не нужен и запрещён workflow policy check.

`promotion.yml` только проверяет успешный trusted push CI run/exact SHA и требует environment
approval. Он НЕ подключается к серверу и НЕ доказывает проверку введённого evidence URL.
Окончательный operator review обязателен. Credentials deployment в workflow отсутствуют.

## Контролируемые действия

Загрузить сохранённый CI `image.tar.gz`, сверить checksum/image ID. Владелец отдельно переносит
эти байты в доверенный registry и фиксирует полученный manifest digest; не пересобирать ветку
на сервере. При несовпадении digest/config остановиться. Каждый Python Dockerfile строится
из корня (`docker build -f backend/Dockerfile .` и аналогично workers); frontend из `frontend`.

На новом стенде создать volume ownership, DB owner/runtime roles/grants и три storage account.
Единственный поддерживаемый entry point создания DB roles: `scripts/ops/roles.py`.
Старые SQL-примеры не поддерживаются и не являются инструкцией для deployment.
Имена четырёх ролей начинаются с DB_NAME + `_`, пароль берётся из соответствующего DSN
с URL decoding. Admin connection берётся из отдельного 0600 env: PGHOST/PGPORT/PGDATABASE,
PGUSER=DB_ADMIN_USER, PGPASSFILE, PGSSLMODE (+PGSSLROOTCERT для remote). Пароли/DSN не печатаются.
Миграционная роль отделена от admin, создаётся NOINHERIT/NOSUPERUSER/NOCREATEROLE/NOCREATEDB;
public schema принадлежит ей, application runtime имеет только USAGE, без CREATE/TEMP.
Runtime DB роли не superuser, не owner схемы, не имеют прав на ops_control. Runtime S3 policy:
ListBucket/GetBucketLocation и Get/Put/DeleteObject только своего bucket; никакого IAM,
bucket policy/lifecycle admin. Init account имеет отдельные bucket-management права.
`storage-init` отказывается менять bucket с существующей policy: провести review, а не отключать check.

```sh
make preflight ENV_FILE=/secure/production.env
make infra-up ENV_FILE=/secure/production.env
# На пустой БД до миграций: data.py mark; account/IAM provisioning отдельно.
make role-init ENV_FILE=/secure/production.env ADMIN_ENV_FILE=/secure/db-admin.env
make storage-init ENV_FILE=/secure/production.env
# Обновление: остановить writers, сделать backup, затем совместимая миграция один раз.
make migrate ENV_FILE=/secure/production.env
make role-grants ENV_FILE=/secure/production.env ADMIN_ENV_FILE=/secure/db-admin.env
make deploy ENV_FILE=/secure/production.env APPROVAL_FILE=/secure/approved-release.json
make smoke ENV_FILE=/secure/production.env
```

Содержимое approval JSON: `reviewer`, `revision` (полный SHA), `ci_run`, `backup_snapshot`,
`restore_evidence`, `schema_compatible: true`, `images` (точный map service -> image@sha256 для
ВСЕХ сервисов effective Compose). Это локальная запись решения, не цифровая подпись и не
способ заменить protected environment. Полный `compose config` содержит секреты: не публиковать.
Без готового IAM, проверенного storage image, модели и TLS даже infra-up может быть заблокирован
preflight; это намеренное fail-closed поведение.

После запуска проверить login/logout/CSRF, scopes/media, upload CPU, очередь до terminal state,
scheduler leadership, maintenance без камер, TTL подписей, CORS/Range и отсутствие секретов в logs.
Сохранить время, SHA/digests, результат каждой проверки. При сбое smoke сервисы не откатываются
автоматически; изолировать ingress и принять решение по совместимости схемы.

## Rollback

Подготовить env с предыдущими проверенными image digests и отдельную approval запись, которая
подтверждает совместимость этих приложений с ТЕКУЩЕЙ схемой. Затем:

```sh
make rollback ENV_FILE=/secure/previous-compatible.env APPROVAL_FILE=/secure/approved-rollback.json
```

Команда меняет только приложения, не PostgreSQL/MinIO, не запускает миграции/downgrade и не
пересобирает образы. Если схема несовместима, остановить writers и воспользоваться отдельным
планом восстановления: возможна потеря данных после точки backup. Автоматического destructive
downgrade нет. После подтверждённого incident провести review причин и закрепить regression test.
