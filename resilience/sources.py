"""Where readings come from: a server over SSH, bots on this computer, or a simulation.

Every source has read(), which returns one snapshot:
    {"at": time, "reached": bool, "why": words, "host": {...}, "bots": {name: {...}}, "music": {...} or None}
"Couldn't reach the server" is a fact about the watcher's view, so it is never reported as a bot being down.
"""

import base64
import importlib.util
import json
from pathlib import Path
import re
import socket
import subprocess
import time

from . import probe

NAME = re.compile(r"[A-Za-z0-9@._-]{1,80}\Z")
SERVER_BOTS = {"production": "actualic-prod", "beta": "actualic-dev"}
MUSIC_UNIT, MUSIC_PORT = "actualic-dev-audio", 2334
# The service says which user and folder to use, so neither is written down here.
ONE_BOT = ('u=$(systemctl show {unit} -p User --value); d=$(systemctl show {unit} -p WorkingDirectory --value); '
           '(cd / && sudo -n -u "$u" "$d/.venv/bin/python" -I -B -c "$s" "$d" {unit} {music} {port} || echo null)')


def snapshot(reached=True, why="", **parts):
    return {"at": time.time(), "reached": reached, "why": why, "host": {}, "bots": {}, "music": None, **parts}


def online(address=("discord.com", 443)):
    """Whether this computer can reach Discord at all, to tell our own lost connection from the server's."""
    try:
        with socket.create_connection(address, timeout=4):
            return True
    except OSError:
        return False


def connection(root):
    """The operator's SSH settings, or None. They stay in the operator's own console folder."""
    try:
        named = json.loads((Path(root) / "config" / "vps-console.local.json").read_text(encoding="utf-8-sig"))
        path = Path(named["entrypoint"]).parent / "vps_common.py"
        if not path.is_file():
            return None
        spec = importlib.util.spec_from_file_location("actualic_resilience_ssh", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return [*module.OPTS, module.HOST]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ImportError):
        return None


class ServerSource:
    """Bots on a server, read over SSH. Nothing is installed there, and one connection reads them all."""

    label = "server"

    def __init__(self, options, bots=None, music=(MUSIC_UNIT, MUSIC_PORT), run=subprocess.run, online=online):
        self.options, self.bots, self.run, self.online = options, dict(bots or SERVER_BOTS), run, online
        self.music = music
        for name in [*self.bots.values(), music[0]]:
            if not NAME.match(name):
                raise ValueError("That isn't a service name.")

    def command(self):
        code = base64.b64encode(Path(probe.__file__).read_bytes()).decode("ascii")
        start = f"s=\"import base64;exec(base64.b64decode('{code}'))\"; "
        return start + "; ".join(ONE_BOT.format(unit=unit, music=self.music[0], port=int(self.music[1])) for unit in self.bots.values())

    def read(self):
        try:
            done = self.run(["ssh", *self.options, "sh -s"], input=self.command().encode("ascii"), capture_output=True,
                            timeout=40, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return self.lost("the server took too long to answer")
        except OSError:
            return snapshot(False, "SSH isn't available on this computer")
        if done.returncode == 255:
            return self.lost("couldn't reach the server over SSH")
        answers = []
        for line in done.stdout.decode("utf-8", "replace").splitlines():
            try:
                answers.append(json.loads(line))
            except ValueError:
                continue
        if len(answers) != len(self.bots) or not any(answers):
            return snapshot(False, "the server answered, but the readings couldn't be taken")
        bots = {name: answer["bot"] for name, answer in zip(self.bots, answers, strict=True) if answer}
        first = next(answer for answer in answers if answer)
        return snapshot(bots=bots, host=first["host"], music=first["music"])

    def lost(self, why):
        if not self.online():
            return snapshot(False, "this computer has no internet connection", ours=True)
        return snapshot(False, why)


class LocalSource:
    """Bots on this computer: a self-hosted bot, or the server itself when Resilience runs there."""

    label = "this computer"

    def __init__(self, bots, music=None):
        """`bots` is {name: {"folder": path, "unit": service or None}}; `music` is {"unit", "port"} or None."""
        self.bots, self.music = bots, music

    def read(self):
        readings = {name: probe.bot(bot["folder"], bot.get("unit")) for name, bot in self.bots.items()}
        folder = next(iter(self.bots.values()))["folder"] if self.bots else "/"
        node = probe.music(self.music.get("unit"), self.music.get("port")) if self.music else None
        return snapshot(bots=readings, host=probe.computer(folder), music=node)


class SimulatedSource:
    """A healthy pretend server that can be broken on purpose, for fire drills and for trying the app."""

    label = "simulation"
    DRILLS = {
        "crash": "Production's service stops",
        "freeze": "Production's process is there but its heartbeat stops",
        "discord": "Both bots lose Discord",
        "slow": "Production's database and event loop slow down",
        "leak": "Production's memory climbs until it runs out",
        "disk": "The server's disk fills up",
        "stall": "The server's disk stops answering for a while",
        "job": "One of production's background jobs stops",
        "music": "The music node stops answering",
        "unreachable": "The server can't be reached",
    }

    def __init__(self, clock=time.time, drill=None):
        self.clock, self.drill, self.since = clock, None, None
        self.born = clock() - 86_400
        if drill:
            self.start(drill)

    def start(self, drill):
        if drill is not None and drill not in self.DRILLS:
            raise ValueError("There's no drill with that name.")
        self.drill, self.since = drill, self.clock()

    def read(self):
        from math import sin

        now = self.clock()
        broken = now - self.since if self.drill else 0
        if self.drill == "unreachable":
            return {**snapshot(False, "couldn't reach the server over SSH"), "at": now}

        def healthy(name, memory, servers):
            wave = sin(now / 47 + servers)
            return {"installed": True, "version": "simulated", "service": "active", "sub": "running", "result": "success",
                    "restarts": 0, "running_for": now - self.born, "started": self.born, "heartbeat_age": 1.2, "ready": True,
                    "maintenance": False, "servers": servers, "latency": round(112 + 9 * wave), "memory": memory + 2e6 * wave,
                    "memory_peak": memory + 9e6, "loop_ms": 1.6 + 0.3 * wave, "db_ms": 5.1 + wave, "db_recent_ms": 5.1 + wave, "db_slowest_ms": 31.0, "command_ms": 80 + 9 * wave,
                    "reply_ms": 210 + 20 * wave, "errors": 0, "log": [[self.born, "INFO", "Connected"]]}

        bots = {"production": healthy("production", 205e6, 5), "beta": healthy("beta", 140e6, 1)}
        host = {"cpus": 2, "memory_total": 3.8e9, "memory_free": 2.4e9, "disk_total": 40e9, "disk_free": 34e9, "load": 0.2}
        music = {"service": "active", "answers": True}
        bot = bots["production"]
        if self.drill == "crash":
            bot.update(service="failed", sub="failed", result="exit-code", ready=False, heartbeat_age=broken + 2, running_for=None)
        elif self.drill == "freeze":
            bot["heartbeat_age"] = broken + 35
        elif self.drill == "discord":
            for one in bots.values():
                one.update(ready=False, latency=None)
                one["log"].append([self.since, "INFO", "Disconnected"])
        elif self.drill == "slow":
            bot.update(db_ms=640.0, db_recent_ms=640.0, db_slowest_ms=4100.0, loop_ms=310.0, errors=9)
        elif self.drill == "leak":
            bot["memory"] = min(3.3e9, bot["memory"] + broken * 9e6)
            host["memory_free"] = max(60e6, 2.4e9 - broken * 9e6)
        elif self.drill == "disk":
            host["disk_free"] = max(2e8, 34e9 - broken * 3e8)
        elif self.drill == "stall":
            host["disk_wait"] = 61.0
            bot.update(db_ms=9100.0, db_recent_ms=9100.0, db_slowest_ms=36500.0)
        elif self.drill == "job":
            bot["jobs_down"] = ["community.birthdays.daily"]
        elif self.drill == "music":
            music.update(service="failed", answers=False)
        return {**snapshot(bots=bots, host=host, music=music), "at": now, "simulated": True}
