"""Incidents seen by the watcher on the server, for the hours when this computer is off."""

import json
import subprocess

UNIT = "actualic-resilience"
# The service says which user and folder to use. "none" means no watcher is installed there, which is fine.
COMMAND = ('d=$(systemctl show {unit} -p WorkingDirectory --value); u=$(systemctl show {unit} -p User --value); '
           'if [ -z "$d" ] || [ ! -d "$d" ]; then echo none; else cd "$d" && exec sudo -n -u "$u" .venv/bin/python -m resilience feed --since {since}; fi')


class RemoteWatcher:
    def __init__(self, options, run=subprocess.run):
        self.options, self.run = options, run

    def sync(self, store):
        """Copy new and changed incidents into this computer's history. Returns how many were new."""
        rows = store.rows("SELECT MAX(opened) AS last FROM incidents WHERE origin = 'server' AND closed IS NOT NULL")
        since = max(0, (rows[0]["last"] or 0) - 86_400)
        done = self.run(["ssh", *self.options, COMMAND.format(unit=UNIT, since=float(since))], input=b"", capture_output=True, timeout=40,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        said = done.stdout.decode("utf-8", "replace").strip()
        if done.returncode == 0 and said == "none":
            return 0
        if done.returncode:
            raise ConnectionError("the server's watcher didn't answer")
        return store.adopt("server", json.loads(said))
