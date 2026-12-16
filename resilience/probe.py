"""Take one reading of a bot and the computer it runs on.

Resilience imports this for a bot on the same computer. For a bot on a server it sends this file over SSH,
where it runs once as the bot's own user and prints JSON. So it uses only Python's standard library, never
writes anything, and returns a fixed list of numbers: no server names, IDs, messages or keys.
"""

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time

LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ ([A-Z]+) (.*)$")
TAIL = 96 * 1024
ERROR_MINUTES = 10


def number(value, low=0, high=1e15):
    return value if type(value) in (int, float) and low <= value <= high else None


def unit(name):
    """What systemd says about a service, or {} where there's no systemd."""
    if not name or not shutil.which("systemctl"):
        return {}
    wanted = ("ActiveState", "SubState", "NRestarts", "ActiveEnterTimestampMonotonic", "Result", "MemoryCurrent")
    try:
        done = subprocess.run(["systemctl", "show", name, "-p", ",".join(wanted)], capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return {}
    said = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    if not said.get("ActiveState"):
        return {}
    answer = {"service": said["ActiveState"], "sub": said.get("SubState", ""), "result": said.get("Result", "")}
    if said.get("NRestarts", "").isdecimal():
        answer["restarts"] = int(said["NRestarts"])
    started = said.get("ActiveEnterTimestampMonotonic", "")
    if started.isdecimal() and int(started):
        answer["running_for"] = round(max(0.0, time.monotonic() - int(started) / 1e6), 1)
    return answer


def job_names(status):
    """Background jobs the bot says have stopped: {name in the code: kind of error}."""
    down = status["jobs"].get("down") if isinstance(status.get("jobs"), dict) else None
    if not isinstance(down, dict):
        return []
    return [name for name in down if isinstance(name, str) and re.fullmatch(r"[a-z_][a-z0-9_.]{0,79}", name)][:10]


def running(pid, created=None):
    """Whether a process is there. None when this computer won't say."""
    if type(pid) is not int or pid <= 0:
        return False
    try:
        import psutil
    except ImportError:
        psutil = None
    if psutil:
        try:
            process = psutil.Process(pid)
            return created is None or abs(process.create_time() - created) < 2
        except psutil.NoSuchProcess:
            return False
        except psutil.Error:
            return None
    if os.name == "nt":
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def log_tail(path, now):
    """Errors in the last ten minutes, and the latest lines. The bot's own log already hides details."""
    try:
        with open(path, "rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - TAIL))
            lines = stream.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return {}
    errors, latest = 0, []
    for line in lines:
        found = LINE.match(line)
        if not found:
            continue
        try:
            at = time.mktime(time.strptime(found[1], "%Y-%m-%d %H:%M:%S"))
        except (ValueError, OverflowError):
            continue
        if found[2] in ("ERROR", "CRITICAL") and now - at <= ERROR_MINUTES * 60:
            errors += 1
        latest.append([at, found[2], found[3][:200]])
    return {"errors": errors, "log": latest[-12:]}


def version(folder):
    try:
        notes = json.loads((folder / "config" / "release_notes.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(notes, dict):
        notes = notes.get("current") or notes.get("version") or notes.get("releases") or list(notes.values())
    if isinstance(notes, list) and notes:
        notes = notes[0]
    if isinstance(notes, dict):
        notes = notes.get("version")
    return notes[:40] if isinstance(notes, str) else None


def bot(folder, service=None):
    """One bot's reading."""
    folder, now = Path(folder), time.time()
    reading = {"installed": folder.is_dir(), "version": version(folder), **unit(service)}
    try:
        status = json.loads((folder / "runtime" / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = None
    if isinstance(status, dict):
        metrics = status.get("metrics") if isinstance(status.get("metrics"), dict) else {}
        memory = metrics.get("memory") if isinstance(metrics.get("memory"), dict) else {}

        def timing(name, measure="p95_ms"):
            part = metrics.get(name)
            return number(part.get(measure)) if isinstance(part, dict) else None

        updated, created = number(status.get("updated")), number(status.get("created"))
        reading.update(
            heartbeat_age=round(max(0.0, now - updated), 1) if updated else None,
            started=created, ready=status.get("ready") is True, maintenance=status.get("maintenance") is True,
            jobs_down=job_names(status), slash_synced=status.get("slash_synced") is not False,
            servers=number(status.get("servers")), latency=number(status.get("latency")),
            memory=number(memory.get("now")), memory_peak=number(memory.get("peak")),
            loop_ms=timing("loop_delay"), db_ms=timing("sqlite"),
            # The bot keeps its last 256 database timings, however old. Only the last ten minutes say how it is now.
            db_recent_ms=timing("sqlite", "recent_p95_ms"), db_slowest_ms=timing("sqlite", "recent_max_ms"), command_ms=timing("command"), reply_ms=timing("first_reply"))
        if "service" not in reading:
            here = running(status.get("pid"), created)
            if here is None:
                here = bool(updated) and now - updated < 60
            reading["service"] = "active" if here else "inactive"
            if here and created:
                reading["running_for"] = round(now - created, 1)
    reading.setdefault("service", "inactive")
    reading.update(log_tail(folder / "runtime" / "console.log", now))
    return reading


def computer(folder="/"):
    """Memory, disk and load of this computer."""
    answer = {"cpus": os.cpu_count()}
    try:
        disk = shutil.disk_usage(folder)
        answer.update(disk_total=disk.total, disk_free=disk.free)
    except OSError:
        pass
    try:
        with open("/proc/meminfo", encoding="ascii") as stream:
            facts = {key: int(rest.split()[0]) * 1024 for key, rest in (line.split(":", 1) for line in stream)}
        answer.update(memory_total=facts["MemTotal"], memory_free=facts["MemAvailable"])
        answer["load"] = os.getloadavg()[0]
        # How much of the last minute everything was stuck waiting for the disk, as a percentage.
        with open("/proc/pressure/io", encoding="ascii") as stream:
            answer["disk_wait"] = float(re.search(r"full .*?avg60=([\d.]+)", stream.read())[1])
    except (OSError, KeyError, ValueError, IndexError, AttributeError, TypeError):
        if "memory_total" in answer:
            return answer
        try:
            import psutil

            memory = psutil.virtual_memory()
            answer.update(memory_total=memory.total, memory_free=memory.available)
        except ImportError:
            pass
    return answer


def answers(port, host="127.0.0.1"):
    try:
        with socket.create_connection((host, int(port)), timeout=2):
            return True
    except (OSError, ValueError):
        return False


def music(service=None, port=None):
    """The music node: its service, and whether anything answers on its port."""
    if not service and not port:
        return None
    reading = unit(service)
    if port:
        reading["answers"] = answers(port)
    return reading


def main(arguments):
    """folder unit music-unit music-port"""
    folder, service, node, port = (arguments + ["", "", "", ""])[:4]
    print(json.dumps({"bot": bot(folder, service), "host": computer(folder), "music": music(node, port)}))


if __name__ == "__main__":
    main(sys.argv[1:])
