"""Setting up a self-hosted bot: each answer is checked for real before anything is written.

Secrets go to Discord, Last.fm or the music node they belong to, over HTTPS (or this computer's own loopback),
and into the bot's own config/.env. They are never kept by Resilience, printed or put in a log.
"""

from dataclasses import dataclass, field
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .recovery import QUIET, python_of

DISCORD, LASTFM = "https://discord.com/api/v10", "https://ws.audioscrobbler.com/2.0/"
AGENT = f"ActualicResilience/{__version__}"
INTENTS = {"Presence": (1 << 12) | (1 << 13), "Server Members": (1 << 14) | (1 << 15), "Message Content": (1 << 18) | (1 << 19)}
# What Actualic's moderation, music and panels use. Administrator is deliberately not asked for.
PERMISSIONS = sum(1 << bit for bit in (1, 2, 4, 5, 6, 7, 8, 10, 11, 13, 14, 15, 16, 17, 18, 20, 21, 22, 23, 24, 27, 28, 29, 34, 38, 40))
NEEDS = ("bot.py", "config/requirements.txt", "management/cli.py")
LEAST_FREE = 2 * 10**9


class Wrong(Exception):
    """An answer that doesn't work, with words that say what to do next."""


@dataclass
class Answers:
    folder: Path | None = None
    values: dict = field(default_factory=dict)  # setting name: value, written to config/.env at the end
    bot: dict = field(default_factory=dict)     # {"name", "id", "missing"} as Discord describes it


def fetch(url, *, headers=None, data=None, timeout=12):
    """JSON from a URL as (status, body). Redirects aren't followed, so a secret can't be sent somewhere else."""

    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *_):
            return None

    request = urllib.request.Request(url, data=data, headers={"User-Agent": AGENT, "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.build_opener(Stay).open(request, timeout=timeout) as reply:
            status, body = reply.status, reply.read(1_000_000)
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read(100_000)
    except (OSError, ValueError):
        raise Wrong("Couldn't connect. Check this computer's internet connection and try again.") from None
    try:
        return status, json.loads(body)
    except ValueError:
        return status, {}


def plain_secret(value, name):
    value = value.strip()
    if not value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value) or "${" in value:
        raise Wrong(f"Paste the whole {name}, without spaces.")
    return value


# Checks ------------------------------------------------------------------------------------------


def check_folder(path):
    """The bot's folder, once it looks like Actualic and has room to work."""
    folder = Path(str(path).strip().strip('"')).expanduser()
    if not folder.is_dir():
        raise Wrong("That folder doesn't exist. Download Actualic first, then give the folder you unpacked it to.")
    missing = [name for name in NEEDS if not (folder / name).is_file()]
    if missing:
        raise Wrong(f"That doesn't look like Actualic: {missing[0]} isn't there.")
    if not (os.access(folder, os.W_OK) and os.access(folder / "config", os.W_OK)):
        raise Wrong("This account can't write to that folder. Move Actualic somewhere you own.")
    if (free := shutil.disk_usage(folder).free) < LEAST_FREE:
        raise Wrong(f"That drive only has {free / 1e9:.1f} GB free. Actualic needs about 2 GB for itself, its data and backups.")
    return folder.resolve()


def check_token(value, fetch=fetch):
    """Ask Discord who a bot token belongs to, and which intents are switched on."""
    token = plain_secret(value, "bot token")
    if token.count(".") != 2:
        raise Wrong("That isn't a bot token. In your application, open Bot, choose Reset Token and copy the new one.")
    status, body = fetch(f"{DISCORD}/applications/@me", headers={"Authorization": f"Bot {token}"})
    if status == 401:
        raise Wrong("Discord doesn't accept that token. Choose Reset Token on the Bot page and paste the new one.")
    if status == 429:
        raise Wrong("Discord asked us to slow down. Wait a minute and try again.")
    if status != 200 or not str(body.get("id", "")).isdecimal():
        raise Wrong("Discord couldn't check the token just now. Try again in a minute.")
    flags = int(body.get("flags") or 0)
    missing = [name for name, bits in INTENTS.items() if not flags & bits]
    return token, {"name": str(body.get("name") or "your bot")[:64], "id": str(body["id"]), "missing": missing}


def invite(bot):
    return "https://discord.com/oauth2/authorize?" + urllib.parse.urlencode(
        {"client_id": bot["id"], "scope": "bot applications.commands", "permissions": PERMISSIONS})


def check_lastfm(key, secret, fetch=fetch):
    """Make the signed request a real Last.fm sign-in starts with, which needs both values to be right."""
    key, secret = plain_secret(key, "API key"), plain_secret(secret, "shared secret")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", key) or not re.fullmatch(r"[0-9a-fA-F]{32}", secret):
        raise Wrong("Both Last.fm values are 32 characters, using 0 to 9 and a to f.")
    signed = hashlib.md5(f"api_key{key}methodauth.getToken{secret}".encode(), usedforsecurity=False).hexdigest()
    form = urllib.parse.urlencode({"method": "auth.getToken", "api_key": key, "api_sig": signed, "format": "json"}).encode()
    _, body = fetch(LASTFM, data=form)
    if body.get("token"):
        return key, secret
    reason = {10: "Last.fm doesn't accept that API key.", 13: "The API key is right, but the shared secret isn't.",
              26: "Last.fm has suspended that API key."}.get(body.get("error"))
    raise Wrong(reason or "Last.fm couldn't check those just now. Try again in a minute.")


def check_dashboard_secret(bot, value, fetch=fetch):
    """Check the OAuth2 client secret belongs to this application."""
    secret = plain_secret(value, "client secret")
    who = base64.b64encode(f"{bot['id']}:{secret}".encode()).decode()
    status, _ = fetch(f"{DISCORD}/oauth2/token", data=b"grant_type=client_credentials&scope=identify",
                      headers={"Authorization": f"Basic {who}", "Content-Type": "application/x-www-form-urlencoded"})
    if status == 200:
        return secret
    raise Wrong("That client secret doesn't belong to this application. Copy it from the OAuth2 page, not the Bot page."
                if status in (400, 401) else "Discord couldn't check the secret just now. Try again in a minute.")


def check_port(value):
    if not (value := str(value).strip()).isascii() or not value.isdecimal() or not 1024 <= int(value) <= 65535:
        raise Wrong("Choose a port from 1024 to 65535.")
    return int(value)


def in_use(port):
    """Whether something on this computer already answers on a port."""
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def free_port(wanted, tries=40):
    """The port asked for, or the next one nothing is using."""
    for port in range(check_port(wanted), min(65536, int(wanted) + tries)):
        if not in_use(port):
            return port
    raise Wrong("Every port near that one is in use. Choose a different number.")


def check_lavalink(port, password, fetch=fetch):
    """Ask the music node on this computer for its version."""
    port, password = check_port(port), plain_secret(password, "Lavalink password")
    try:
        status, body = fetch(f"http://127.0.0.1:{port}/v4/info", headers={"Authorization": password}, timeout=5)
    except Wrong:
        raise Wrong(f"Nothing answered on port {port}. Start Lavalink first, or skip music for now.") from None
    if status in (401, 403):
        raise Wrong("Lavalink answered, but it doesn't accept that password. It's in Lavalink's application.yml.")
    if status != 200:
        raise Wrong("Something answered on that port, but it isn't Lavalink 4.")
    return port, password, str((body.get("version") or {}).get("semver", "4"))[:20]


# Writing the settings ----------------------------------------------------------------------------


def quoted(value):
    value = str(value)
    if any(ord(c) < 32 or ord(c) == 127 for c in value) or "${" in value:
        raise Wrong("Settings can't contain control characters or ${.")
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def names_in(path):
    return re.findall(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=", path.read_text(encoding="utf-8-sig"), re.M) if path.is_file() else []


def preview(answers):
    """What saving would do, by setting name only. No value is ever shown."""
    env = answers.folder / "config" / ".env"
    there = set(names_in(env))
    lines = [("change " if name in there else "add    ") + name for name in answers.values]
    kept = [name for name in there if name not in answers.values]
    if kept:
        lines.append(f"keep    {len(kept)} setting{'' if len(kept) == 1 else 's'} you already had")
    if env.is_file():
        lines.append("save    a copy of the current settings first, so this can be undone")
    if not (answers.folder / "config" / "session.key").exists() and "ACTUALIC_SESSION_KEY_FILE" not in there:
        lines.append("create  config/session.key, which encrypts Last.fm sign-ins")
    return lines


def write_private(path, content):
    """Replace a file in one step, readable only by this account, so a crash can't leave half of it."""
    stream = NamedTemporaryFile(dir=path.parent, prefix=".env.", delete=False)
    waiting = Path(stream.name)
    try:
        with stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            waiting.chmod(0o600)
        os.replace(waiting, path)
    finally:
        waiting.unlink(missing_ok=True)


def save(answers):
    """Write the settings and return the saved copy of the old ones, or None if there weren't any."""
    config = answers.folder / "config"
    env, key = config / ".env", config / "session.key"
    old = env.read_bytes() if env.is_file() else None
    values = dict(answers.values)
    if "ACTUALIC_SESSION_KEY_FILE" not in names_in(env):
        if not key.exists():
            write_private(key, base64.urlsafe_b64encode(secrets.token_bytes(32)) + b"\n")
        values["ACTUALIC_SESSION_KEY_FILE"] = key.absolute().as_posix()
    kept = None
    if old is not None:
        kept = config / f".env.before-{time.strftime('%Y%m%d-%H%M%S')}"
        write_private(kept, old)
    lines = (old or b"# Private Actualic configuration\n").decode("utf-8-sig").splitlines()
    done = set()
    for i, line in enumerate(lines):
        found = re.match(r"\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=", line)
        if found and found[1] in values:
            lines[i] = f"{found[1]}={quoted(values[found[1]])}"
            done.add(found[1])
    lines += [f"{name}={quoted(value)}" for name, value in values.items() if name not in done]
    write_private(env, ("\n".join(lines) + "\n").encode("utf-8"))
    return kept


def saved_settings(folder):
    return sorted((Path(folder) / "config").glob(".env.before-*"), reverse=True)


def undo(folder, kept=None):
    """Go back to earlier settings. The ones being replaced are kept too, so an undo can be undone."""
    config = Path(folder) / "config"
    earlier = saved_settings(folder)
    kept = Path(kept) if kept else (earlier[0] if earlier else None)
    if kept is None or kept not in earlier:
        raise Wrong("There are no earlier settings to go back to.")
    env = config / ".env"
    content = kept.read_bytes()
    if env.is_file():
        name = config / f".env.before-{time.strftime('%Y%m%d-%H%M%S')}"
        while name.exists():
            name = name.with_name(name.name + "b")
        write_private(name, env.read_bytes())
    write_private(env, content)
    return kept


# Installing and starting -------------------------------------------------------------------------


def install_steps(folder, music=False):
    """The commands that install what the bot needs, into its own environment."""
    folder = Path(folder)
    steps = []
    if python_of(folder) == Path(sys.executable):
        steps.append(("Make the bot its own Python environment", [sys.executable, "-m", "venv", ".venv"]))
    inside = folder / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    files = ["config/requirements.txt"] + (["config/requirements-music.txt"] if music and (folder / "config/requirements-music.txt").is_file() else [])
    for name in files:
        steps.append((f"Install {name}", [str(inside), "-m", "pip", "install", "--disable-pip-version-check", "-r", name]))
    return steps


def install(folder, music=False, say=lambda words: None, run=subprocess.run):
    if sys.version_info < (3, 12):
        raise Wrong("Actualic needs Python 3.12 or newer. Install Python 3.14, then run this again with it.")
    for words, command in install_steps(folder, music):
        say(words)
        try:
            done = run(command, cwd=folder, capture_output=True, timeout=1200, **QUIET)
        except (OSError, subprocess.TimeoutExpired):
            raise Wrong(f"{words} didn't finish. Check the internet connection and run this step again.") from None
        if done.returncode:
            said = (done.stderr or done.stdout).decode("utf-8", "replace").strip().splitlines()
            raise Wrong(f"{words} failed: {said[-1][:200] if said else 'no reason given'}")


def doctor(folder, run=subprocess.run):
    """The bot's own setup check, line by line."""
    try:
        done = run([str(python_of(Path(folder))), "-m", "management.cli", "doctor"], cwd=folder, capture_output=True, timeout=120,
                   env={**os.environ, "PYTHONIOENCODING": "utf-8"}, **QUIET)
    except (OSError, subprocess.TimeoutExpired):
        raise Wrong("The bot's setup check didn't finish.") from None
    return done.returncode == 0, done.stdout.decode("utf-8", "replace").splitlines()


def check_servers(token, fetch=fetch):
    """Which permissions the bot lacks in the first server it has joined, or None if it hasn't joined one."""
    status, guilds = fetch(f"{DISCORD}/users/@me/guilds?limit=1", headers={"Authorization": f"Bot {token}"})
    if status != 200 or not isinstance(guilds, list) or not guilds:
        return None
    have = int(guilds[0].get("permissions") or 0)
    names = {1 << 1: "Kick Members", 1 << 2: "Ban Members", 1 << 4: "Manage Channels", 1 << 10: "View Channels", 1 << 11: "Send Messages",
             1 << 13: "Manage Messages", 1 << 14: "Embed Links", 1 << 16: "Read Message History", 1 << 28: "Manage Roles", 1 << 40: "Time Out Members"}
    return [] if have & (1 << 3) else [name for bit, name in names.items() if not have & bit]
