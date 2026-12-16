"""python -m resilience: the app, or one of its commands."""

import argparse
import json
from pathlib import Path
import signal
import sys
import time

from . import __version__, engine, recovery, sources
from .store import Store, data_folder
from .watcher import Busy, Lock, Watcher

BESIDE = ("Actualic-studio", "Actualic", "Actualic-public", "Actualic-Bot")


def config():
    """This computer's own choices, from config.json in the data folder."""
    try:
        found = json.loads((data_folder() / "config.json").read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def actualic_folder(named=None):
    """The Actualic checkout to work with: the one named, the one saved, or one beside this folder."""
    choices = [named, config().get("actualic_folder"), *(Path(__file__).resolve().parents[2] / name for name in BESIDE)]
    return next((Path(c) for c in choices if c and (Path(c) / "bot.py").is_file()), None)


def choose(arguments):
    """(source, tools, root) for this computer: a simulation, this computer's bots, or the server over SSH."""
    if arguments.simulate:
        return sources.SimulatedSource(drill=arguments.fault), None, None
    saved, root = config(), actualic_folder(arguments.folder)
    if saved.get("bots") and not arguments.folder:
        bots = {name: {"folder": bot["folder"], "unit": bot.get("unit")} for name, bot in saved["bots"].items()}
        folders = {name: bot["folder"] for name, bot in bots.items() if not bot["unit"]}
        tools = recovery.FolderTools(folders, data_folder() / "backups") if folders else None
        return sources.LocalSource(bots, saved.get("music")), tools, root
    options = sources.connection(root) if root and not arguments.local else None
    if options:
        return sources.ServerSource(options), recovery.ServerTools.find(root, options), root
    if root:
        return sources.LocalSource({"bot": {"folder": root}}), recovery.FolderTools({"bot": root}, data_folder() / "backups"), root
    return sources.LocalSource({}), None, None


def show(reading, health):
    lines = []
    for name, part in health.items():
        lines.append(f"{part.state:<9} {engine.label(name):<15} {part.words()}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="resilience", description="Actualic Resilience: watches Actualic, and helps when it fails.")
    parser.add_argument("--version", action="version", version=f"Actualic Resilience {__version__}")
    parser.add_argument("--folder", help="the Actualic folder to use")
    parser.add_argument("--local", action="store_true", help="watch the bot on this computer, not the server")
    parser.add_argument("--simulate", action="store_true", help="use a pretend server")
    parser.add_argument("--fault", choices=sources.SimulatedSource.DRILLS, help="use a pretend server with this fault")
    parser.add_argument("--calm", action="store_true", help="no shaking, flashing or flying")
    parser.add_argument("--no-film", action="store_true", help="skip the boot sequence")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("status", help="take one reading and print it")
    commands.add_parser("watch", help="keep watching without the app, for a server")
    feed = commands.add_parser("feed", help="print incidents as JSON, for another Resilience to read")
    feed.add_argument("--since", type=float, default=0)
    drill = commands.add_parser("drill", help="practise a fault on pretend readings")
    drill.add_argument("name", choices=sources.SimulatedSource.DRILLS)
    web = commands.add_parser("web", help="open the web panel on this computer")
    web.add_argument("--port", type=int)
    commands.add_parser("calibrate", help="show how the boot sequence looks in this terminal").add_argument("seconds", type=float, nargs="?", default=5.4)
    arguments = parser.parse_args(argv)
    arguments.simulate = arguments.simulate or bool(arguments.fault)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    if arguments.command == "drill":
        for seconds, kind, words in recovery.drill(arguments.name):
            print(f"{seconds:>4}s  {kind:<9} {words}")
        return 0
    if arguments.command == "feed":
        store = Store()
        rows = [row for row in store.incidents(500) if (row["closed"] or 1e12) >= arguments.since and row["origin"] == "here"]
        print(json.dumps([store.incident(row["id"]) for row in rows]))
        return 0
    source, tools, root = choose(arguments)
    if arguments.command == "status":
        reading = source.read()
        health = engine.assess(reading)
        print(show(reading, health))
        return 0 if engine.overall(health) in ("ok", "paused") else 1
    if arguments.command == "watch":
        return watch(source)
    if arguments.command == "web":
        from .web.server import serve

        return serve(source, port=arguments.port, config=config())
    if arguments.command == "calibrate":
        return still(arguments.seconds)

    from .ui.app import ResilienceApp

    remote = None
    if isinstance(source, sources.ServerSource) and config().get("server_watcher", True):
        from .remote import RemoteWatcher

        remote = RemoteWatcher(source.options)
    store = None
    if arguments.simulate:
        store = Store(data_folder() / "simulation" / "resilience.db")
    app = ResilienceApp(source, store, root=root, tools=tools, remote=remote, calm=arguments.calm, film=False if arguments.no_film else None)
    app.run()
    return 0


def watch(source):
    """Watch until stopped. Prints only what changes, so a service's log stays short."""
    store = Store()
    try:
        lock = Lock().take()
    except Busy as busy:
        print(busy)
        return 1

    def changed(what, known):
        found = store.incident(known)
        print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {what} {engine.label(found['component'])}: {found['title']}", flush=True)

    watcher = Watcher(store, source, every=store.settings().get("every", 30), limits=store.settings().get("limits"), on_change=changed)
    for name in ("SIGTERM", "SIGINT"):
        signal.signal(getattr(signal, name), lambda *_: watcher.stop(wait=0))
    print(f"Resilience {__version__} is watching {source.label}.", flush=True)
    watcher.run()
    store.close()
    lock.release()
    return 0


def still(seconds):
    import shutil

    from rich.console import Console
    from rich.text import Text

    from .art.boot import Boot

    size = shutil.get_terminal_size()
    frame = Boot([]).frame(size.columns - 1, size.lines - 2, seconds)
    console = Console()
    for row, colours in zip(frame.chars, frame.rgb):
        text = Text()
        for letter, (r, g, b) in zip(row, colours):
            text.append(letter, f"rgb({r},{g},{b})")
        console.print(text, no_wrap=True, crop=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
