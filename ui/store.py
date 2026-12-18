"""Small per-user metadata store. Each terminal record and its cap commit together."""
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

HISTORY_LIMIT = 200


def default_directory():
    if os.name == "nt":
        parent = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        parent = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return parent / "TurboTransfer"


class LocalState:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory is not None else default_directory()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "dashboard.sqlite3"
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY, date TEXT, status TEXT, size INTEGER, files INTEGER,
                duration REAL, average REAL, requested TEXT, strategy TEXT, verification TEXT)""")
            db.execute("CREATE TABLE IF NOT EXISTS appearance (id INTEGER PRIMARY KEY, theme TEXT)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=0.1)

    def theme(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT theme FROM appearance WHERE id=1").fetchone()
        return row[0] if row and row[0] in ("Dark", "Light") else "Dark"

    def set_theme(self, value):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO appearance VALUES (1, ?)", (value,))

    def record(self, snapshot):
        with closing(self.connect()) as db, db:
            db.execute("""INSERT INTO history
                (date,status,size,files,duration,average,requested,strategy,verification)
                VALUES (?,?,?,?,?,?,?,?,?)""", (
                datetime.now().astimezone().isoformat(timespec="seconds"), snapshot.state,
                snapshot.bytes_done, snapshot.files_done, snapshot.elapsed_seconds,
                snapshot.end_to_end_bps, snapshot.strategy_requested, snapshot.strategy_used,
                snapshot.verification))
            db.execute("""DELETE FROM history WHERE id IN
                (SELECT id FROM history ORDER BY id DESC LIMIT -1 OFFSET ?)""", (HISTORY_LIMIT,))

    def history(self):
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT * FROM history ORDER BY id DESC LIMIT ?", (HISTORY_LIMIT,))]
