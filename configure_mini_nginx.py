"""Publish the Mini App on the exact HTTPS host already used by the bot.

Run with the system Python in isolated mode. Only public routing parameters
cross the privilege boundary. Neither bot tokens nor .env are needed here.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time

ROOT = Path("/etc/nginx")
CERTS = Path("/etc/letsencrypt/live")
START = "# BEGIN managed GFS Mini App"
END = "# END managed GFS Mini App"
PREFIX = "/mini/approach"
TOKEN = re.compile(r"""\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|(?:\\.|\$\{\w+\}|[^\s{};'"#\\])+""")
DOMAIN = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}")


class SetupError(Exception):
    pass


def run(*args):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35)
    if result.returncode:
        raise SetupError(f"Ошибка {args[0]} {args[1]}. Проверьте состояние nginx и журнал службы.")
    return result.stdout.decode()


def servers(source):
    """Recognise directives only at server depth. Ignore comments and quoted braces."""
    frames, args = [], []
    pos = 0
    while pos < len(source):
        m = TOKEN.match(source, pos)
        if m is None:
            raise SetupError("Нестандартный синтаксис nginx. Автоправка отменена.")
        word, pos = m.group(), m.end()
        if word.isspace() or word.startswith("#"):
            continue
        if word not in (";", "{", "}"):
            args.append(word.strip("'\""))
            continue
        if frames and args:
            frames[-1][1].append(args)
        if word == "{":
            frames.append((args, [], pos))
        if word == "}":
            if not frames:
                raise SetupError("Неполный блок nginx.")
            block, directives, start = frames.pop()
            if block == ["server"] and (not frames or frames[-1][0] == ["http"]):
                yield start, m.start(), directives
        args = []
    if frames or args:
        raise SetupError("Неполный файл nginx.")


def location(upstream, hooks=()):
    entries = "".join(f"""
    location = {hook} {{
        proxy_pass http://{upstream};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
    }}""" for hook in sorted(set(hooks)))
    return f"""{START}
    location ^~ /mini/approach/ {{
        access_log off;
        client_max_body_size 24k;
        proxy_pass http://{upstream};
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_cache off;
    }}{entries}
    {END}"""


def candidate(host, upstream, hooks, dump):
    # Read only active config files listed by nginx -T, never the dump's
    # concatenated text. Resolve sites-enabled symlinks to their original file.
    paths = {Path(p).resolve() for p in re.findall(r"^# configuration file (/.+):$", dump, re.M)}
    matches = []
    for path in paths:
        if not path.is_relative_to(ROOT.resolve()) or not path.is_file():
            continue
        source = path.read_bytes().decode()
        if host not in source:
            continue
        for start, stop, directives in servers(source):
            if not any(d[0] == "server_name" and host in d[1:] for d in directives):
                continue
            if not any(d[0] == "listen" and len(d) > 1 and d[1].split(":")[-1] == "443"
                       and "ssl" in d[2:] for d in directives):
                continue
            matches.append((path, source, start, stop, directives))
    if len(matches) > 1:
        raise SetupError("Несколько HTTPS-блоков для домена. Выберите внешний режим.")
    if matches:
        path, source, start, stop, directives = matches[0]
        body = source[start:stop]
        dedicated = source.startswith("# GFS dedicated HTTPS site\n") and path == ROOT/"conf.d"/f"gfs-mini-{host}.conf"
        if START in body or END in body:
            if body.count(START) != 1 or body.count(END) != 1 or body.index(END) < body.index(START):
                raise SetupError("Повреждены границы блока Mini App.")
            begin, end = start+body.index(START), start+body.index(END)+len(END)
            existing = source[begin:end]
            old_hooks = re.findall(r"location = (/webhooks/(?:max|vk)) ", existing) if dedicated else []
            old_upstream = re.search(r"proxy_pass http://((?:127\.0\.0\.1|\[::1\]):\d+);", existing)
            if not old_upstream or location(old_upstream[1], old_hooks) != existing:
                raise SetupError("Управляемый блок изменён вручную. Сохраняю его без правок.")
        else:
            if any(d[0] == "location" and any(PREFIX in arg for arg in d) for d in directives):
                raise SetupError("Найден пользовательский location Mini App. Проверьте его вручную.")
            begin = end = stop
        block = location(upstream, hooks if dedicated else ())
        if begin == end:
            block = "\n    " + block + "\n"
        return path, source[:begin]+block+source[end:]

    # A fresh host must already have a trusted certificate. Do not issue
    # certificates for arbitrary webhook domains or replace a default site.
    cert = CERTS/host
    if not all((cert/name).is_file() for name in ("fullchain.pem", "privkey.pem")):
        raise SetupError(f"Нет точного HTTPS-блока nginx или сертификата для {host}.")
    path = ROOT/"conf.d"/f"gfs-mini-{host}.conf"
    if path.exists() or path.is_symlink() or not path.parent.is_dir() or path.parent.is_symlink():
        raise SetupError("Нельзя безопасно создать отдельный конфиг nginx.")
    return path, f"""# GFS dedicated HTTPS site
server {{
    listen 443 ssl;
    server_name {host};
    ssl_certificate {cert}/fullchain.pem;
    ssl_certificate_key {cert}/privkey.pem;
    {location(upstream, hooks)}
    location / {{ return 404; }}
}}
"""


def atomic(path, data):
    old = path.stat() if path.exists() else None
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            if old:
                os.fchown(f.fileno(), old.st_uid, old.st_gid)
            os.fchmod(f.fileno(), (old.st_mode & 0o777) if old else 0o644)
            os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def apply(path, content, check):
    old = path.read_bytes() if path.exists() else None
    if old == content.encode():
        raise SetupError("Блок уже установлен. Проверьте DNS, TLS и доступность порта 443.")
    if old is not None:
        if path.is_symlink() or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o022:
            raise SetupError("Небезопасный владелец или режим файла nginx.")
        backup = ROOT/"gfs-backups"
        if backup.is_symlink():
            raise SetupError("Каталог резервных копий не должен быть ссылкой.")
        backup.mkdir(mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=backup, prefix=path.name+".", delete=False) as f:
            f.write(old)
            print(f"Копия nginx · {f.name}", file=sys.stderr)
    changed = False
    try:
        atomic(path, content.encode())
        run("nginx", "-t")
        changed = True
        run("systemctl", "reload", "nginx")
        for delay in (0.3, 1, 2):
            time.sleep(delay)
            if check():
                return
        raise SetupError("Проверка Mini App по HTTPS после reload не прошла.")
    except BaseException:
        try:
            if old is None:
                path.unlink(missing_ok=True)
            else:
                atomic(path, old)
            run("nginx", "-t")
            if changed:
                run("systemctl", "reload", "nginx")
        except Exception as exc:
            raise RuntimeError("Не удалось подтвердить откат nginx. Проверьте конфигурацию.") from exc
        raise


def probe(host, platforms, port=None):
    result = {}
    for platform in platforms:
        path = PREFIX+"/"+platform
        for method, suffix in (("GET", ""), ("POST", "/init")):
            conn = (http.client.HTTPConnection(host, port, timeout=4) if port else
                    http.client.HTTPSConnection(host, timeout=5, context=ssl.create_default_context()))
            try:
                conn.request(method, path+suffix, body=b"{}" if suffix else None,
                             headers={"Content-Type": "application/json"})
                response = conn.getresponse()
                if not suffix:
                    marker = response.getheader("X-GFS-Mini-Instance", "")
                    if (response.status != 200 or not re.fullmatch("[0-9a-f]{32}", marker)
                            or b'id="wheel"' not in response.read(65536)):
                        return None
                    result[platform] = marker
                elif response.status != 401:
                    return None
            finally:
                conn.close()
    return result


def configure(config, allow_install=False):
    base = config["base"]
    host = base.removeprefix("https://").removesuffix(PREFIX)
    port, addr = config["port"], config["host"]
    platforms, hooks = config["platforms"], config["hooks"]
    if (not DOMAIN.fullmatch(host) or base != f"https://{host}{PREFIX}" or
            type(port) is not int or not 1 <= port <= 65535 or not platforms or
            not set(platforms) <= {"telegram", "max"} or not set(hooks) <= {"/webhooks/max", "/webhooks/vk"}):
        raise SetupError("Проверьте HTTPS-домен и порт runtime.")
    if addr in ("127.0.0.1", "localhost", "0.0.0.0"):
        addr, upstream = "127.0.0.1", f"127.0.0.1:{port}"
    elif addr in ("::", "::1"):
        addr, upstream = "::1", f"[::1]:{port}"
    else:
        raise SetupError("Для автоматического прокси нужен локальный runtime.")
    local = probe(addr, platforms, port)
    if not local:
        raise SetupError("Локальный Mini App не прошёл проверку страницы и авторизации.")

    def public_ok():
        try:
            return probe(host, platforms) == local
        except (OSError, http.client.HTTPException):
            return False

    if public_ok():
        return
    if config["mode"] == "external":
        raise SetupError("Проверьте HTTPS на внешнем прокси.")
    if not shutil.which("nginx"):
        if (not allow_install or not shutil.which("apt-get") or
                not all((CERTS/host/name).is_file() for name in ("fullchain.pem", "privkey.pem"))):
            raise SetupError("Для установки nginx нужен локальный сертификат и разрешённый apt.")
        # Avoid introducing another reverse proxy alongside an existing service.
        for service_port in (80, 443):
            try:
                with socket.socket() as sock:
                    sock.bind(("0.0.0.0", service_port))
            except OSError:
                raise SetupError("Порт 80 или 443 занят. Проверьте внешний прокси.") from None
        subprocess.run(["apt-get", "install", "-y", "nginx"], check=True, timeout=180)
        run("systemctl", "enable", "--now", "nginx")
    path, content = candidate(host, upstream, hooks, run("nginx", "-T"))
    apply(path, content, public_ok)


if __name__ == "__main__":
    try:
        configure(json.loads(sys.argv[1]), "--install" in sys.argv[2:])
    except (SetupError, OSError, subprocess.SubprocessError, http.client.HTTPException,
            ValueError, KeyError, TypeError) as exc:
        print(f"Mini App · {exc}", file=sys.stderr)
        sys.exit(2)
