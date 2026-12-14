"""Installer for a dedicated Ubuntu 24.04+ VM. Build the single-file kit with 'pack'."""
import argparse
import base64
import contextlib
import getpass
import hashlib
import http.cookiejar
from http.client import HTTPException
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess as sp
import sys
import tempfile
import time
from urllib.error import HTTPError
import urllib.request
from urllib.parse import urlsplit
import uuid
import zipfile

PRODUCTION_HOME = Path("/etc/attendance-lgtu")
HOME = PRODUCTION_HOME
ROOT = HOME / "release"
ENV = HOME / "production.env"
APPROVAL = HOME / "approved-release.json"
PY = HOME / "venv/bin/python"
PROJECT = "attendance-prod-lgtu"
PREVIEW = False
PREVIEW_SETTINGS = dict(APP_HOST="localhost", MEDIA_HOST="127.0.0.1",
                        HTTPS_BIND="127.0.0.1", HTTPS_PORT="18443", CAMERA_ALLOWED_CIDRS="")
IMAGE_SERVICES = {"POSTGRES_IMAGE": "db", "MINIO_IMAGE": "minio", "BACKEND_IMAGE": "backend",
                  "FRONTEND_IMAGE": "frontend", "RECOGNITION_IMAGE": "recognition-worker",
                  "CAPTURE_IMAGE": "capture-manager", "GATEWAY_IMAGE": "gateway"}
FILES = [".env.example", "docker-compose.yml", "recognition/model-manifest.json",
         *["scripts/ops/" + f for f in ("gateway.conf.template", "common.py", "manage.py",
            "roles.py", "data.py", "requirements.txt")]]


def check(value, message):
    if not value:
        raise SystemExit(message)


def run(*args, **kw):
    return sp.run([str(a) for a in args], check=True, **kw)


def load_model(repo, manifest, model_file, fetch_model):
    path = model_file if model_file is not None else repo / manifest["filename"]
    expected_sha = manifest["sha256"]
    if path.is_file():
        model = path.read_bytes()
        if hashlib.sha256(model).hexdigest() == expected_sha:
            return model
        check(model_file is None and fetch_model, f"SHA-256 файла весов не совпадает: {path}")
        print(f"SHA-256 локальных весов не совпадает: {path}. Скачиваю проверенную версию.", flush=True)
    elif model_file is not None:
        raise SystemExit(f"Файл весов не найден: {path}")

    check(fetch_model, "Нет весов: укажите --model-file /путь/yolov8n.pt или --fetch-model.")
    max_bytes = 32 * 1024 * 1024
    try:
        with urllib.request.urlopen(manifest["source"], timeout=60) as response:
            model = response.read(max_bytes + 1)
    except HTTPError as exc:
        raise SystemExit(f"GitHub вернул HTTP {exc.code} при загрузке весов. Можно указать --model-file.") from None
    except (OSError, HTTPException):
        raise SystemExit("Не удалось скачать веса. Проверьте HTTPS-доступ к GitHub или укажите --model-file.") from None
    check(len(model) <= max_bytes, "Загруженный файл весов превышает 32 МиБ")
    check(hashlib.sha256(model).hexdigest() == expected_sha, "SHA-256 загруженных весов не совпадает с manifest")
    return model


def pack(target, model_file=None, fetch_model=False):
    repo = Path(__file__).resolve().parents[1]
    def git(*args):
        return run("git", *args, cwd=repo, stdout=sp.PIPE).stdout
    revision = git("rev-parse", "HEAD").decode().strip()
    payload = {p: git("show", revision + ":" + p) for p in FILES}
    manifest = json.loads(payload["recognition/model-manifest.json"])
    model = load_model(repo, manifest, model_file, fetch_model)
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as z:
        z.writestr("__main__.py", git("show", revision + ":scripts/lgtu_deploy.py"))
        for name, data in payload.items():
            z.writestr(name, data)
        z.writestr("model.pt", model)
        z.writestr("revision", revision)


def write_new(path, value):
    with path.open("x") as f:
        f.write(value)


def update_env(changes):
    lines = ENV.read_text().splitlines()
    with tempfile.NamedTemporaryFile(mode="w", dir=HOME, delete=False) as f:
        for line in lines:
            key = line.partition("=")[0]
            print(key + "=" + changes[key] if key in changes else line, file=f)
    os.replace(f.name, ENV)


def select_release(preview):
    global PREVIEW, HOME, ROOT, ENV, APPROVAL, PY, PROJECT
    PREVIEW = preview
    if preview:
        HOME = PRODUCTION_HOME / "preview"
        ENV = HOME / "production.env"
        PY = HOME / "venv/bin/python"
        PROJECT = "attendance-prod-lgtu-preview"
    kit = Path(sys.argv[0])
    check(zipfile.is_zipfile(kit), "Используйте ./deploy или соберите архив командой pack.")
    with zipfile.ZipFile(kit) as z:
        revision = z.read("revision").decode()
    check(re.fullmatch(r"[a-f0-9]{40,64}", revision), "Неверная ревизия в PYZ")
    legacy = HOME / "release"
    marker = legacy / "revision"
    ROOT = legacy if marker.is_file() and marker.read_text() == revision else HOME / "releases" / revision
    installed = HOME / "installed"
    check(not installed.exists() or installed.read_text() == revision,
          "Для этой ВМ установлена другая ревизия. Используйте её PYZ или следуйте регламенту обновления.")


def preview_images():
    revision = (ROOT / "revision").read_text()
    tag = f"attendance-lgtu-preview/{{}}:{revision}"
    return {
        "POSTGRES_IMAGE": "postgres:16-bookworm@sha256:cd0e9518bda5f2ea667ff84d22795d089720c883f288e215d97ce57437e8ef37",
        "GATEWAY_IMAGE": "nginx/nginx-unprivileged:1.30.8-alpine@sha256:00dd7b9d89a7683b2681184cbaa9535aa98d93d3a138ddd9ad323a16f000e35c",
        "MINIO_IMAGE": tag.format("minio"),
        "BACKEND_IMAGE": tag.format("backend"),
        "FRONTEND_IMAGE": tag.format("frontend"),
        "RECOGNITION_IMAGE": tag.format("recognition"),
        "CAPTURE_IMAGE": tag.format("capture"),
    }


def configure():
    """Take image digests from the reviewed service map, never invent a release."""
    sys.path.insert(0, str(ROOT / "scripts/ops"))
    from common import read_env
    env = read_env(ENV)
    changes = {}
    if PREVIEW:
        changes.update(PREVIEW_SETTINGS)
        changes.update(TLS_CERT_FILE=str(HOME / "fullchain.pem"), TLS_KEY_FILE=str(HOME / "privkey.pem"))
        changes.update(preview_images())
    else:
        evidence = json.loads(APPROVAL.read_text())
        check(evidence.get("revision") == (ROOT / "revision").read_text(), "Допуск для другой ревизии")
        for key, service in IMAGE_SERVICES.items():
            if not env.get(key):
                changes[key] = evidence["images"][service]
        if env.get("HTTPS_BIND") == "127.0.0.1":
            changes["HTTPS_BIND"] = str(private_bind(input("Внутренний IPv4 этой ВМ: ").strip()))
        for name, prompt in [("APP_HOST","DNS приложения"), ("MEDIA_HOST","DNS медиа")]:
            if env[name].endswith(".invalid"):
                changes[name] = input(prompt + ": ").strip()
    model = Path(env["MODEL_FILE"])
    managed_model = model == HOME / "release/model.pt" or (
        model.name == "model.pt" and model.parent.parent == HOME / "releases"
    )
    if managed_model and model != ROOT / "model.pt":
        changes["MODEL_FILE"] = str(ROOT / "model.pt")
        changes["MODEL_SHA256"] = json.loads((ROOT / FILES[2]).read_text())["sha256"]
    if changes:
        update_env(changes)


def prepare():
    with zipfile.ZipFile(sys.argv[0]) as z:
        for name in [*FILES, "revision", "model.pt"]:
            path = ROOT / name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = z.read(name)
            if path.exists():
                check(path.read_bytes() == data, f"Existing release differs: {name}; no upgrade attempted")
            else:
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                    f.write(data)
                os.replace(f.name, path)
        # Mounted read-only inside the worker: host directory remains root-only.
        (ROOT / "model.pt").chmod(0o444)
        (ROOT / "scripts/ops/gateway.conf.template").chmod(0o444)
    if not ENV.exists():
        db = PROJECT.replace("-", "_")
        key = lambda: secrets.token_hex(24)
        values = dict(COMPOSE_PROJECT_NAME=PROJECT, DB_NAME=db, DB_ADMIN_PASSWORD=key(),
                      MINIO_BUCKET=PROJECT, MINIO_ROOT_USER="lgtu_owner", MINIO_ROOT_PASSWORD=key(),
                      MINIO_ACCESS_KEY="lgtu_runtime", MINIO_SECRET_KEY=key(),
                      MINIO_INIT_ACCESS_KEY="lgtu_init", MINIO_INIT_SECRET_KEY=key(),
                      CAMERA_ENCRYPTION_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
                      HTTPS_BIND="127.0.0.1", MODEL_FILE=str(ROOT / "model.pt"),
                      MODEL_SHA256=json.loads((ROOT / FILES[2]).read_text())["sha256"],
                      RECOGNITION_MODEL_VERSION="v8.3.0", TLS_CERT_FILE=str(HOME / "fullchain.pem"),
                      TLS_KEY_FILE=str(HOME / "privkey.pem"))
        for role in ("backend", "migration", "capture", "recognition"):
            values[role.upper() + "_DATABASE_URL"] = f"postgresql://{db}_{role}:{key()}@db:5432/{db}"
        lines = []
        for line in (ROOT / ".env.example").read_text().splitlines():
            k, sep, _ = line.partition("=")
            lines.append(k + "=" + values[k] if sep and k in values else line)
        write_new(ENV, "\n".join(lines) + "\n")
    if not (HOME / "instance").exists():
        write_new(HOME / "instance", str(uuid.uuid4()))
    print(f"Настройки: {ENV}.", flush=True)


def preview_certificate():
    cert, key = HOME / "fullchain.pem", HOME / "privkey.pem"
    if cert.is_file() and key.is_file():
        return
    with tempfile.TemporaryDirectory(dir=HOME) as temp:
        temp = Path(temp)
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-keyout", temp / "key.pem", "-out", temp / "cert.pem", stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        os.replace(temp / "key.pem", key)
        os.replace(temp / "cert.pem", cert)


def bootstrap():
    pkgs = ["python3-venv", "ca-certificates", "openssl", "util-linux"]
    if not shutil.which("docker"):
        pkgs += ["docker.io", "docker-compose-v2"]
    elif sp.run(["docker", "compose", "version"], capture_output=True).returncode:
        ce = sp.run(["dpkg-query", "-W", "-f=${db:Status-Status}", "docker-ce-cli"], capture_output=True)
        pkgs.append("docker-compose-plugin" if ce.stdout == b"installed" else "docker-compose-v2")
    run("apt-get", "update")
    run("apt-get", "--no-remove", "install", "-y", *pkgs)
    run("systemctl", "enable", "--now", "docker")
    run("docker", "compose", "version")
    run(sys.executable, "-m", "venv", PY.parents[1])
    wheels = HOME / "wheels"
    run(PY, "-m", "pip", "install", *(["--no-index", "--find-links", wheels] if wheels.is_dir() else []),
        "-r", ROOT / "scripts/ops/requirements.txt")


def networks(env):
    try:
        nets = [ipaddress.ip_network(v.strip()) for v in env["CAMERA_ALLOWED_CIDRS"].split(",") if v.strip()]
    except ValueError:
        raise SystemExit("Неверная запись сети камеры. Пример одного IP: 10.1.2.3/32.") from None
    private = [ipaddress.ip_network(x) for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    check(all(n.version == 4 and any(n.subnet_of(p) for p in private) for n in nets),
          "Укажите только выделенные частные подсети камер (или /32)")
    return nets


def private_bind(value):
    addr = ipaddress.IPv4Address(value)
    check(any(addr in ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")),
          "Укажите внутренний IPv4 интерфейса ВМ, не публичный и не loopback")
    return addr


def setup_ops():
    sys.path.insert(0, str(ROOT / "scripts/ops"))
    import common
    env = common.read_env(ENV)
    images = preview_images() if PREVIEW else {}
    common.validate_env(env, local_images=images.values())
    check(env["COMPOSE_PROJECT_NAME"] == PROJECT, "Неверный проект")
    if PREVIEW:
        check(all(env.get(key) == value for key, value in PREVIEW_SETTINGS.items()),
              "Тестовый запуск доступен только на localhost:18443 и без камер")
        check(all(env.get(key) == value for key, value in images.items()), "Неверные образы тестового запуска")
    else:
        private_bind(env["HTTPS_BIND"])
    networks(env)
    ctx = common.compose_environment(env)
    # Always operate on the local daemon, regardless of the user's Docker context.
    def dc(*args, **kw):
        return run("docker", "--host", "unix:///var/run/docker.sock", *common.compose_args(env, ENV)[1:],
                   "--profile", "camera", "--profile", "ops", *args, env=ctx, **kw)
    return env, dc


def inspect_release(env, dc):
    import common
    from roles import role_config
    role_config(env)
    cfg = json.loads(dc("config", "--format", "json", stdout=sp.PIPE).stdout)
    local_images = preview_images().values() if PREVIEW else ()
    common.validate_config(cfg, local_images=local_images)
    if PREVIEW:
        ports = cfg["services"]["gateway"]["ports"]
        check(len(ports) == 1 and ports[0].get("host_ip") == "127.0.0.1"
              and str(ports[0].get("published")) == "18443" and ports[0].get("protocol") == "tcp",
              "Тестовый HTTPS должен слушать только 127.0.0.1:18443")
    else:
        rec = json.loads(APPROVAL.read_text())
        images = {k: v["image"] for k, v in cfg["services"].items()}
        check(rec.get("revision") == (ROOT / "revision").read_text() and rec.get("images") == images
              and rec.get("schema_compatible") is True and all(rec.get(k) for k in
              ("reviewer", "ci_run", "backup_snapshot", "restore_evidence")), "Нет согласованного допуска для этих образов/SHA")
    check({socket.gethostbyname(env[k]) for k in ("APP_HOST", "MEDIA_HOST")} == {env["HTTPS_BIND"]}, "Проверьте внутренний DNS")
    with socket.socket() as probe:
        probe.bind((env["HTTPS_BIND"], 0))
    cert, key = (Path(env[k]) for k in ("TLS_CERT_FILE", "TLS_KEY_FILE"))
    check(cert.is_file() and key.is_file(), "Нет TLS сертификата или ключа")
    trust = ("-CAfile", cert) if PREVIEW else ()
    for mode, host in [("-verify_hostname", env["APP_HOST"]),
                       ("-verify_ip" if PREVIEW else "-verify_hostname", env["MEDIA_HOST"])]:
        run("openssl", "verify", *trust, "-purpose", "sslserver", mode, host,
            "-untrusted", cert, cert, stdout=sp.PIPE)
    check(run("openssl", "x509", "-in", cert, "-pubkey", "-noout", stdout=sp.PIPE).stdout ==
          run("openssl", "pkey", "-in", key, "-pubout", stdout=sp.PIPE).stdout, "Ключ не соответствует сертификату")
    # Gateway runs as uid 101. Do not relax permissions on the supplied key.
    check(key.stat().st_mode & 7 == 0, "TLS key readable by others")
    model = Path(env["MODEL_FILE"])
    check(hashlib.sha256(model.read_bytes()).hexdigest() == env["MODEL_SHA256"] ==
          json.loads((ROOT / FILES[2]).read_text())["sha256"], "Неверные веса модели")
    return cfg


def in_namespace(dc, service, action):
    cid = dc("ps", "-q", service, stdout=sp.PIPE).stdout.decode().strip()
    pid = run("docker", "inspect", "-f", "{{.State.Pid}}", cid, stdout=sp.PIPE).stdout.decode().strip()
    check(pid.isdigit() and int(pid) > 1, f"Контейнер {service} не запущен")
    target = ("--preview",) if PREVIEW else ()
    run("nsenter", "-t", pid, "-n", PY, Path(sys.argv[0]).resolve(), action, *target)


def db_setup(env, grants):
    import psycopg2
    from roles import initialize, apply_grants
    from data import provision_marker, identity
    with contextlib.closing(psycopg2.connect(host="127.0.0.1", user=env["DB_ADMIN_USER"], dbname=env["DB_NAME"],
                           password=env["DB_ADMIN_PASSWORD"], connect_timeout=5)) as conn:
        ident = (HOME / "instance").read_text()
        with conn, conn.cursor() as c:
            c.execute("SELECT to_regnamespace('ops_control')")
            if c.fetchone()[0] is None:
                check(not grants, "Нет метки базы")
                provision_marker(conn, dict(PGDATABASE=env["DB_NAME"], OPS_MODE="production",
                                           OPS_NAMESPACE=PROJECT, OPS_INSTANCE_ID=ident))
            check(identity(conn) == (env["DB_NAME"], ("production", PROJECT, ident)), "Чужая база")
            c.execute("SELECT to_regclass('public.alembic_version')")
            migrated = c.fetchone()[0] is not None
        if grants:
            apply_grants(conn, env)
        elif not migrated:
            initialize(conn, env)


def storage(env):
    from minio import MinioAdmin
    from minio.credentials import StaticProvider
    admin = MinioAdmin("127.0.0.1:9000", StaticProvider(env["MINIO_ROOT_USER"], env["MINIO_ROOT_PASSWORD"]), secure=False)
    bucket = "arn:aws:s3:::" + env["MINIO_BUCKET"]
    for _ in range(40):
        try:
            admin.info()
            break
        except Exception:
            time.sleep(1)
    for prefix, name, rights in [("MINIO_INIT_", "lgtu-bucket-init",
            ["s3:CreateBucket", "s3:GetBucketPolicy", "s3:GetLifecycleConfiguration", "s3:PutLifecycleConfiguration"]),
            ("MINIO_", "lgtu-media", [])]:
        statements = [dict(Effect="Allow", Action=["s3:GetBucketLocation", "s3:ListBucket", *rights], Resource=[bucket])]
        if not rights:
            statements.append(dict(Effect="Allow", Action=["s3:GetObject", "s3:PutObject", "s3:DeleteObject",
                "s3:AbortMultipartUpload", "s3:ListMultipartUploadParts"], Resource=[bucket + "/*"]))
        with tempfile.NamedTemporaryFile(mode="w") as f:
            json.dump(dict(Version="2012-10-17", Statement=statements), f)
            f.flush()
            admin.policy_add(name, f.name)
        user = env[prefix + "ACCESS_KEY"]
        admin.user_add(user, env[prefix + "SECRET_KEY"])
        admin.policy_set(name, user=user)


def install(env, dc, *, create_admin):
    cfg = inspect_release(env, dc)
    check(not (HOME / "installed").exists(), "Уже установлено. Используйте run или doctor.")
    root = Path(run("docker", "info", "-f", "{{.DockerRootDir}}", stdout=sp.PIPE).stdout.decode().strip())
    min_free_gib = 5 if PREVIEW else 40
    check(shutil.disk_usage(root).free >= min_free_gib * 1024**3,
          f"Необходимо не менее {min_free_gib} ГиБ свободного места Docker")
    refs = {service["image"] for name, service in cfg["services"].items()
            if not PREVIEW or name != "capture-manager"}
    for ref in sorted(refs):
        if sp.run(["docker", "image", "inspect", ref], stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode:
            check("@sha256:" in ref, "Соберите тестовые образы командой ./deploy --preview install.")
            run("docker", "pull", ref)
    tag = (HOME / "instance").read_text()
    for key, uid in [("pgdata", 999), ("miniodata", 1000)]:
        name = cfg["volumes"][key]["name"]
        if sp.run(["docker", "volume", "inspect", name], stdout=sp.DEVNULL, stderr=sp.DEVNULL).returncode:
            run("docker", "volume", "create", "--label", "attendance.instance=" + tag,
                "--label", "com.docker.compose.project=" + PROJECT, "--label", "com.docker.compose.volume=" + key, name)
        vol = json.loads(run("docker", "volume", "inspect", name, stdout=sp.PIPE).stdout)[0]
        check((vol["Labels"] or {}).get("attendance.instance") == tag and vol["Driver"] == "local"
              and not vol["Options"], "Неизвестный том; остановка без изменения данных")
        os.chown(vol["Mountpoint"], uid, uid)
    # Dedicated root-only directory isolates the bind source from other host users.
    key = Path(env["TLS_KEY_FILE"])
    check(key.parent == HOME and not key.is_symlink(), "Используйте отдельную копию ключа в /etc/attendance-lgtu")
    cert = Path(env["TLS_CERT_FILE"])
    check(cert.parent == HOME and not cert.is_symlink(), "Разместите копию fullchain.pem в каталоге установки")
    cert.chmod(0o444)
    os.chown(key, 0, 101)
    key.chmod(0o640)
    pull = ("--pull", "never") if PREVIEW else ()
    print("Запускаю PostgreSQL и хранилище.", flush=True)
    dc("up", "-d", "--wait", "--wait-timeout", "120", "--no-build", *pull, "db", "minio")
    print("Настраиваю роли базы и доступ к хранилищу.", flush=True)
    in_namespace(dc, "db", "_roles")
    in_namespace(dc, "minio", "_storage")
    print("Создаю бакет и применяю миграции.", flush=True)
    for job in ("storage-init", "migrate"):
        dc("run", "--rm", "--no-deps", "-T", *pull, job)
    in_namespace(dc, "db", "_grants")
    from manage import SERVICES
    print("Запускаю API, фоновые службы и фронтенд.", flush=True)
    dc("up", "-d", "--no-build", "--wait", "--wait-timeout", "180", *pull, *SERVICES,
       *(["capture-manager"] if networks(env) else []))
    health(env)
    write_new(HOME / "installed", (ROOT / "revision").read_text())
    print("Службы запущены. Автостарт: docker.service + restart: unless-stopped.")
    if create_admin:
        dc("exec", "backend", "python", "-m", "app.admin", input("Имя первого администратора: ").strip())
    else:
        command = "./deploy --preview admin" if PREVIEW else "./deploy admin"
        print(f"Для создания администратора выполните {command}.")


def health(env):
    from manage import smoke
    context = ssl.create_default_context(cafile=env["TLS_CERT_FILE"]) if PREVIEW else None
    for i in range(20):
        try:
            smoke(env, context=context)
            return
        except (ValueError, OSError):
            if i == 19:
                raise
            time.sleep(2)


def camera_network(env, dc, cidrs):
    check(cidrs is not None, "Укажите --cidrs, например --cidrs 10.1.2.3/32")
    nets = networks({**env, "CAMERA_ALLOWED_CIDRS": cidrs})
    check(nets, "Укажите хотя бы один IP камеры или подсеть")
    inspect_release(env, dc)
    update_env({"CAMERA_ALLOWED_CIDRS": ",".join(map(str, nets))})
    env, dc = setup_ops()
    dc("up", "-d", "--no-deps", "--no-build", "--wait", "--wait-timeout", "120",
       "backend", "capture-manager")
    dc("restart", "gateway")
    health(env)
    print("Сети камер применены. Добавьте RTSP-адрес командой camera или через интерфейс.")


def camera_host(addr):
    try:
        p = urlsplit(addr)
        host = ipaddress.IPv4Address(p.hostname or "")
        check(p.scheme == "rtsp" and not p.fragment and (p.port is None or p.port > 0)
              and len(addr) <= 1000 and not any(c.isspace() for c in addr), "Некорректный RTSP URL")
        networks({"CAMERA_ALLOWED_CIDRS": f"{host}/32"})
        return host
    except (ValueError, TypeError):
        raise SystemExit("Требуется RTSP URL с частным IPv4-адресом камеры") from None


def camera_inventory(path):
    check(path is not None, "Укажите --file с закрытым JSON камер")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        info = os.fstat(source.fileno())
        check(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077
              and info.st_uid in {os.getuid(), int(os.environ.get("SUDO_UID", os.getuid()))},
              "Нужен обычный файл владельца с правами 600 или 400")
        raw = source.read(65537)
    check(len(raw) <= 65536, "Слишком большой файл камер")
    rows = json.loads(raw)
    check(isinstance(rows, list) and 1 <= len(rows) <= 100, "Ожидается список из 1–100 камер")
    for row in rows:
        check(isinstance(row, dict) and set(row) == {"room", "name", "rtsp_url"} and
              all(isinstance(v, str) and v and v == v.strip() for v in row.values())
              and len(row["room"]) <= 50 and len(row["name"]) <= 100, "Некорректная строка списка камер")
        camera_host(row["rtsp_url"])
    for key in ("room", "name", "rtsp_url"):
        check(len({row[key] for row in rows}) == len(rows), "В списке повторяется аудитория, имя или поток")
    return rows


def enable_camera_hosts(env, dc, rows, allow_hosts):
    nets = networks(env)
    hosts = {camera_host(row["rtsp_url"]) for row in rows}
    missing = sorted(host for host in hosts if not any(host in net for net in nets))
    if missing:
        check(allow_hosts, "Есть камеры вне разрешённых сетей. Проверьте список и добавьте --allow-hosts для допуска их /32.")
        camera_network(env, dc, ",".join([*map(str, nets), *(f"{host}/32" for host in missing)]))
        env, dc = setup_ops()
    inspect_release(env, dc)
    dc("up", "-d", "--no-deps", "--no-build", "--pull", "never", "--wait", "backend", "capture-manager")
    return env, dc


def camera_snapshot(dc, addr):
    # A single explicitly supplied camera. Never discover or scan the campus network.
    snap = """import sys,subprocess
from cryptography.fernet import Fernet
from app.config import settings
from app.camera_security import camera_url
url=camera_url('encrypted:'+Fernet(settings.camera_encryption_key.encode()).encrypt(sys.stdin.buffer.read()).decode(),settings)
r=subprocess.run(['ffmpeg','-nostdin','-v','error','-rtsp_transport','tcp','-protocol_whitelist','tcp,rtp,rtsp','-i',url,'-frames:v','1','-vf','scale=1920:1080:force_original_aspect_ratio=decrease','-f','image2pipe','-vcodec','mjpeg','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=20)
sys.stdout.buffer.write(r.stdout);sys.exit(r.returncode)
"""
    data = dc("exec", "-T", "capture-manager", "python", "-c", snap, input=addr.encode(),
              stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=30).stdout
    check(data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"), "Не удалось получить JPEG")
    dest = HOME / "last-camera.jpg"
    dest.write_bytes(data)
    print(f"RTSP/TCP: получен кадр {dest} (доступ только root).")

def commission_cameras(env, dc, rows, allow_hosts):
    env, dc = enable_camera_hosts(env, dc, rows, allow_hosts)
    with login(env) as call:
        for row in rows:
            room = row["room"]
            print(f"Аудитория {room}: проверка RTSP/TCP…", flush=True)
            camera_snapshot(dc, row["rtsp_url"])
            try:
                cam = call("/cameras/commission", dict(classroom_number=room, name=row["name"],
                           rtsp_url=row["rtsp_url"], capture_group=env.get("CAPTURE_GROUP", "default")), "POST")
            except HTTPError as exc:
                raise SystemExit(f"Аудитория {room}: HTTP {exc.code}. Проверьте версию API, права и существующие привязки.") from None
            print(f"Аудитория {room}: основная камера ID {cam['id']}.")


@contextlib.contextmanager
def login(env):
    api = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                     urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    base = f"https://{env['APP_HOST']}:{env.get('HTTPS_PORT','8443')}/api/v1"
    headers = {"Content-Type": "application/json"}
    def call(path, payload=None, method=None, extra=None):
        data = payload if isinstance(payload, bytes) or payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(base + path, data, headers={**headers, **(extra or {})}, method=method)
        with api.open(req, timeout=30) as res:
            return json.loads(res.read() or b"null")
    session = call("/auth/login", dict(username=input("Администратор приложения: "), password=getpass.getpass()))
    headers["X-CSRF-Token"] = session["csrf_token"]
    try:
        yield call
    finally:
        call("/auth/logout", {}, "POST")


def calibrate(env, photo, reference):
    check(reference is not None and 0 <= reference <= 1000, "Нужно число видимых людей: --count N (0–1000)")
    check(photo.stat().st_size <= 20 * 1024**2, "Фото больше 20 МиБ")
    data = photo.read_bytes()
    ext = "png" if data.startswith(b"\x89PNG\r\n\x1a\n") else "jpeg"
    check(ext == "png" or data.startswith(b"\xff\xd8"), "Нужен JPEG или PNG")
    counts = {}
    with login(env) as call:
        for threshold in (0.2, 0.35, 0.5):
            boundary = secrets.token_hex(20)
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                     for k, v in dict(confidence_threshold=threshold, reference_people_count=reference,
                                      label="camera-calibration").items()]
            parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="sample.{ext}"\r\nContent-Type: image/{ext}\r\n\r\n'.encode(),
                      data, f'\r\n--{boundary}--\r\n'.encode()]
            job = call("/recognition/uploads", b"".join(parts), "POST", {
                "Content-Type": "multipart/form-data; boundary=" + boundary,
                "Idempotency-Key": str(uuid.uuid4())})
            path = f"/recognition/uploads/{job['id']}"
            for _ in range(180):
                state = call(path)["job"]
                check(state["status"] != "failed", f"Ошибка распознавания: материал {job['id']}")
                if state["result"]:
                    break
                time.sleep(2)
            else:
                raise SystemExit(f"Таймаут очереди; проверьте материал {job['id']}")
            n = counts[threshold] = state["result"]["people_count"]
            print(f"Порог {threshold}: найдено {n}, отклонение {n-reference:+d}, материал {job['id']}", flush=True)
    best = min(counts, key=lambda t: (abs(counts[t]-reference), abs(float(t)-0.35)))
    print("Порог для проверки на других кадрах:", best, "(не применён глобально).")


class NoMediaRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def check_upload_media(env, identity, call):
    path = f"/recognition/uploads/{identity}"
    item = call(path)
    job = item["job"]
    check(job["status"] == "completed", f"Материал {identity}: статус {job['status']}; требуется завершённое задание")
    result = job["result"] or {}
    meta = result.get("inference_metadata") or {}
    check(meta.get("provenance") == "server_inference" and meta.get("model_sha256") == env["MODEL_SHA256"]
          and result.get("sampled_frames", 0) > 0, "Нет результата от серверной модели текущего релиза")
    links = call(path + "/media")
    origin = f"https://{env['APP_HOST']}:{env.get('HTTPS_PORT', '8443')}"
    # No API cookie, redirects or ambient proxy: exercise the same signed gateway path as the browser.
    reader = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoMediaRedirect())
    for key in ("source", "annotated"):
        url = links.get(key + "_url")
        check(url and url.startswith(f"/_media/{env['MINIO_BUCKET']}/") and urlsplit(url).query,
              f"{key}: нет действующей ссылки через шлюз (проверьте срок хранения и версию API)")
        req = urllib.request.Request(origin + url, headers={"Range": "bytes=0-1"})
        try:
            with reader.open(req, timeout=15) as response:
                bounds = re.fullmatch(r"bytes 0-1/(\d+)", response.headers.get("Content-Range", ""))
                check(response.status == 206 and bounds, f"{key}: шлюз не вернул диапазон байтов")
                size, first = int(bounds[1]), response.read(3)
                check(len(first) == 2 and size >= 2, f"{key}: неполный ответ хранилища")
                if key == "source":
                    check(size == item["size_bytes"], "Размер исходного файла отличается от записи в БД")
                else:
                    check(first == b"\xff\xd8" and response.headers.get_content_type() == "image/jpeg",
                          "Вместо контрольного JPEG шлюз вернул другой формат")
        except HTTPError as exc:
            raise SystemExit(f"{key}: шлюз вернул HTTP {exc.code}; проверьте шлюз, подпись и часы сервера") from None
    print(f"Материал {identity}: модель релиза, кадров {result['sampled_frames']}, "
          f"найдено людей {result['people_count']}. Исходник и контрольный JPEG доступны через HTTPS.")


def main():
    parser = argparse.ArgumentParser(description="ЛГТУ: установка, запуск и диагностика на самой ВМ",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog="""На выделенной ВМ с sudo и systemd:
  sudo python3 lgtu-deploy.pyz prepare       создать /etc/attendance-lgtu и секреты
  sudo python3 lgtu-deploy.pyz install       первый запуск: IAM, БД, миграции, службы, администратор
  sudo python3 lgtu-deploy.pyz camera        проверить RTSP и добавить камеру в пустую аудиторию
  sudo python3 lgtu-deploy.pyz debug         получить контрольный JPEG без регистрации камеры
  sudo python3 lgtu-deploy.pyz calibrate --count 15   сравнить 3 порога по последнему JPEG
  sudo python3 lgtu-deploy.pyz doctor        проверить HTTPS, готовность API и закрытый доступ
  sudo python3 lgtu-deploy.pyz run           повторный запуск без миграций и смены паролей

Перед install: согласованный approved-release.json из регламента проекта, fullchain.pem и
privkey.pem в /etc/attendance-lgtu; внутренний УЦ должен быть доверенным. Имена приложения и
медиа указывают на внутренний IPv4 ВМ. ACL для TCP 8443 согласовать с ИТ (либо использовать
SSH-туннель с теми же DNS-именами). SSH и правила межсетевого экрана скрипт не меняет.
Нужны доступ к apt и источнику Python-пакетов (или локальные зеркала, wheels/), 7 образов
с утверждёнными digest локально или в доступном registry. Без них установка остановится.
Пароли камер вводятся без эха. Диагностический JPEG сохраняется только на ВМ.
Калибровка создаёт 3 материала в закрытом журнале сервера; можно указать --photo FILE.
Число --count задаётся по ручной разметке. Глобальные параметры камер не перезаписываются.""")
    parser.add_argument("action", choices=["pack","prepare","install","run","start","stop","status","doctor","admin","camera-network","camera","debug","calibrate",
                                            "verify-recognition","camera-import","_roles","_storage","_grants"])
    parser.add_argument("--preview", action="store_true", help="Отдельный тестовый запуск на 127.0.0.1:18443")
    parser.add_argument("--no-admin", action="store_true", help="Установить службы и создать администратора позднее командой admin")
    parser.add_argument("--cidrs", help="Разрешённые IP/подсети камер через запятую для camera-network")
    parser.add_argument("--output", default="lgtu-deploy.pyz")
    parser.add_argument("--model-file", type=Path, help="Файл проверенных весов для pack")
    parser.add_argument("--fetch-model", action="store_true", help="Для pack: загрузить веса по manifest, если их нет")
    parser.add_argument("--photo", type=Path)
    parser.add_argument("--file", type=Path, help="Закрытый список камер JSON (600)")
    parser.add_argument("--room", help="Номер аудитории как в расписании")
    parser.add_argument("--name", help="Уникальное имя камеры")
    parser.add_argument("--allow-hosts", action="store_true", help="Добавить только недостающие IP камер как /32")
    parser.add_argument("--count", type=int)
    parser.add_argument("--upload-id", type=int, help="Номер завершённого материала в журнале распознавания")
    args = parser.parse_args()
    if args.action == "verify-recognition":
        check(args.upload_id and args.upload_id > 0, "Укажите --upload-id с положительным номером материала")
    if args.action == "pack":
        return pack(args.output, args.model_file, args.fetch_model)
    check(sys.platform == "linux" and os.geteuid() == 0, "Запустите через sudo на Ubuntu Server")
    check(sys.version_info >= (3,11), "Нужен Python 3.11+ (Ubuntu 24.04 LTS рекомендуется)")
    os.umask(0o077)
    for k in list(os.environ):
        if k.startswith(("COMPOSE_", "DOCKER_")):
            del os.environ[k]
    os.environ["DOCKER_HOST"] = "unix:///var/run/docker.sock"
    if args.preview:
        check(args.action not in ("camera-network", "camera", "camera-import", "debug", "calibrate", "verify-recognition"), "Команда доступна в штатной установке")
    else:
        check(args.action != "stop", "Команда stop предназначена для --preview.")
    homes = (HOME, HOME / "preview") if args.preview else (HOME,)
    for home in homes:
        home.mkdir(mode=0o700, exist_ok=True)
        check(not home.is_symlink() and home.stat().st_uid == 0 and not home.stat().st_mode & 0o077,
              "Небезопасный каталог настроек")
    import fcntl
    select_release(args.preview)
    if args.action in ("prepare", "install"):
        with (HOME / "operation.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            prepare()
            if args.action == "install" and Path(sys.executable) != PY:
                check(not (HOME / "installed").exists(), "Уже установлено. Используйте run или doctor.")
                check('ID=ubuntu' in Path("/etc/os-release").read_text().splitlines(), "Нужна Ubuntu Server")
                if not PREVIEW:
                    check(APPROVAL.is_file(), f"Сначала разместите согласованный допуск: {APPROVAL}")
                configure()
                if not (HOME / "ops-ready").exists():
                    bootstrap()
                    write_new(HOME / "ops-ready", "1")
                if PREVIEW:
                    preview_certificate()
                run("systemctl", "enable", "--now", "docker")
    if args.preview and args.action in ("prepare", "install"):
        print("Локальный тест: https://localhost:18443. Подключайтесь через SSH-туннель.")
    if args.action == "prepare":
        return
    for key in ("http_proxy", "https_proxy", "no_proxy", "all_proxy"):
        os.environ.pop(key, None)
        os.environ.pop(key.upper(), None)
    os.environ["NO_PROXY"] = "*"
    if Path(sys.executable) != PY:
        check(PY.exists(), "Сначала выполните install")
        os.execv(str(PY), [str(PY), str(Path(sys.argv[0]).resolve()), *sys.argv[1:]])
    env, dc = setup_ops()
    a = args.action
    if a in ("_roles","_grants"):
        return db_setup(env, a == "_grants")
    if a == "_storage":
        return storage(env)
    if a == "verify-recognition":
        with login(env) as call:
            return check_upload_media(env, args.upload_id, call)
    with (HOME / "operation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if a == "install":
            return install(env, dc, create_admin=not args.no_admin)
        if a == "status":
            return dc("ps", "-a")
        if a == "doctor":
            dc("ps", "-a")
            return health(env)
        if a == "admin":
            return dc("exec", "backend", "python", "-m", "app.admin", input("Имя администратора: ").strip())
        check((HOME / "installed").is_file(), "Установка не завершена")
        if a in ("run", "start"):
            from manage import SERVICES
            dc("start", "db", "minio", *SERVICES, *(["capture-manager"] if networks(env) else []))
            return health(env)
        if a == "stop":
            return dc("stop")
        if a == "camera-network":
            return camera_network(env, dc, args.cidrs)
        if a == "camera-import":
            return commission_cameras(env, dc, camera_inventory(args.file), args.allow_hosts)
        if a in ("camera", "debug"):
            addr = getpass.getpass("RTSP URL (скрытый ввод): ")
            if a == "debug":
                _, dc = enable_camera_hosts(env, dc, [{"rtsp_url": addr}], False)
                return camera_snapshot(dc, addr)
            room = (args.room or input("Аудитория: ")).strip()
            name = (args.name or f"cam-{room}-primary").strip()
            check(0 < len(room) <= 50 and 0 < len(name) <= 100, "Проверьте номер аудитории и имя камеры")
            return commission_cameras(env, dc, [dict(room=room, name=name, rtsp_url=addr)], args.allow_hosts)
        return calibrate(env, args.photo or HOME / "last-camera.jpg", args.count)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        # Exceptions can contain credentials, RTSP URLs and Compose arguments.
        sys.exit(f"Операция остановлена: {type(exc).__name__}. Проверьте настройки и статус служб.")
