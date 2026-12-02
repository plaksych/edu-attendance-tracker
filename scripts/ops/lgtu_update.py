"""Poll the production branch from inside the campus network."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPOSITORY = "plaksych/edu-attendance-tracker"
ORIGIN = f"https://github.com/{REPOSITORY}.git"
TRACKED_REF = "refs/remotes/origin/production"
KITS = Path("/usr/local/lib/attendance-lgtu")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, token=None, data=None):
    if urlsplit(url).scheme != "https":
        raise ValueError("Для исходящих HTTP-запросов требуется HTTPS")
    headers = {"User-Agent": "attendance-lgtu-updater"}
    if data is not None:
        headers.update({"Accept": "application/vnd.github+json",
                        "Content-Type": "application/json"})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return build_opener(NoRedirect()).open(Request(url, data=data, headers=headers), timeout=15)


def read_token(path):
    if not path.exists():
        return None
    if path.stat().st_uid != 0 or path.stat().st_mode & 0o077:
        raise ValueError("Файл токена должен принадлежать root и иметь права 0600")
    return path.read_text().strip()


def log(message):
    print(message, flush=True)


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        json.dump(data, out)
    os.replace(out.name, path)


def publish(state_dir, home, mode, revision, outcome, description):
    record = dict(sha=revision, state=outcome, description=description)
    save(state_dir / "result.json", record)
    published = state_dir / "published.json"
    try:
        token = read_token(home / "github-status-token")
        if not token or (published.is_file() and json.loads(published.read_text()) == record):
            return
        payload = dict(state=outcome, context=f"lgtu/{mode}", description=description)
        with request(f"https://api.github.com/repos/{REPOSITORY}/statuses/{revision}",
                     token, json.dumps(payload).encode()):
            pass
        save(published, record)
    except (OSError, ValueError) as exc:
        log(f"Статус GitHub не отправлен ({type(exc).__name__}); результат записан на сервере.")


def git(repo, *args, output=False):
    command = ["git", "-C", repo, *args]
    if output:
        return subprocess.check_output(command, text=True).strip()
    subprocess.run(command, check=True)


def sha(text):
    if not re.fullmatch(r"[a-f0-9]{40}", text):
        raise ValueError("Некорректный SHA релиза")
    return text


def model_options(home, installed, checkout):
    current = home / "releases" / installed / "model.pt"
    legacy = home / "release"
    if (legacy / "revision").is_file() and (legacy / "revision").read_text() == installed:
        current = legacy / "model.pt"
    manifest = json.loads((checkout / "recognition/model-manifest.json").read_text())
    if current.is_file():
        with current.open("rb") as model:
            if hashlib.file_digest(model, "sha256").hexdigest() == manifest["sha256"]:
                return ["--model-file", current]
    return ["--fetch-model"]


def approval_for(home, pending, temp):
    if pending:
        return home / "updating-approval.json"
    url = os.environ.get("ATTENDANCE_APPROVAL_URL")
    if not url:
        return home / "approved-release.json"
    path = temp / "approved-release.json"
    with request(url, read_token(home / "approval-token")) as response:
        payload = response.read(64 * 1024 + 1)
    if len(payload) > 64 * 1024:
        raise ValueError("Допуск превышает 64 КиБ")
    path.write_bytes(payload)
    return path


def deploy_revision(mode, home, temp, repo, installed, revision, approval):
    checkout = temp / "checkout"
    git(repo, "clone", "--quiet", "--shared", "--no-checkout", repo, checkout)
    git(checkout, "checkout", "--quiet", "--detach", revision)
    kit = KITS / f"{revision}.pyz"
    python = sys.executable
    if not kit.is_file():
        packed = temp / "release.pyz"
        subprocess.run(
            [python, "-I", "scripts/lgtu_deploy.py", "pack", "--output", packed,
             *model_options(home, installed, checkout)], cwd=checkout, check=True
        )
        subprocess.run(["install", "-d", "-m", "0755", KITS], check=True)
        subprocess.run(["install", "-m", "0644", packed, kit], check=True)
    if mode == "preview":
        log(f"Сборка Docker-образов {revision}.")
        subprocess.run(["./deploy", "--preview", "build"], cwd=checkout, check=True)
        log(f"Образы {revision} готовы.")
    flags = ["--preview"] if mode == "preview" else ["--approval-file", approval]
    subprocess.run([python, "-I", kit, "upgrade", *flags], check=True)


def poll(mode, home, state_dir):
    installed = sha((home / "installed").read_text().strip())
    pending_file = home / "updating"
    pending = sha(pending_file.read_text().strip()) if pending_file.is_file() else None
    repo = state_dir / "git"
    if not repo.is_dir():
        git(state_dir, "init", "--quiet", "--bare", repo)
    git(repo, "fetch", "--quiet", "--no-tags", ORIGIN, f"+refs/heads/production:{TRACKED_REF}")
    head = sha(git(repo, "rev-parse", TRACKED_REF, output=True))

    with tempfile.TemporaryDirectory(dir=state_dir) as directory:
        temp = Path(directory)
        approval = None
        if mode == "production":
            approval = approval_for(home, pending, temp)
            if not approval.is_file():
                log(f"Ожидаю допуск production. Ветка: {head}, установлено: {installed}.")
                return
            revision = sha(json.loads(approval.read_text())["revision"])
        else:
            revision = pending or head

        if revision == installed and not pending:
            last = state_dir / "result.json"
            if last.is_file():
                result = json.loads(last.read_text())
                if result["sha"] == installed and result["state"] == "success":
                    publish(state_dir, home, mode, installed, "success", result["description"])
            log(f"Уже установлена ревизия {installed}. Ветка: {head}.")
            return

        log(f"Обновление {mode}: {installed} → {revision}.")
        try:
            git(repo, "merge-base", "--is-ancestor", installed, revision)
            git(repo, "merge-base", "--is-ancestor", revision, head)
            deploy_revision(mode, home, temp, repo, installed, revision, approval)
        except subprocess.CalledProcessError as exc:
            description = ("Docker build failed. See the server journal."
                           if exc.cmd == ["./deploy", "--preview", "build"]
                           else "Update failed. See the server journal.")
            publish(state_dir, home, mode, revision, "failure", description)
            raise
        except (OSError, ValueError, KeyError):
            publish(state_dir, home, mode, revision, "failure", "Update failed. See the server journal.")
            raise
        publish(state_dir, home, mode, revision, "success", "Services started; HTTPS, API and frontend passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preview", "production"))
    mode = parser.parse_args().mode
    os.umask(0o077)
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    home = Path("/etc/attendance-lgtu")
    if mode == "preview":
        home /= "preview"
    try:
        poll(mode, home, Path(os.environ["STATE_DIRECTORY"]))
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Обновление прервано: команда завершилась с кодом {exc.returncode}.") from None
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"Обновление прервано ({type(exc).__name__}). Проверьте конфигурацию и доступ.") from None


if __name__ == "__main__":
    main()
