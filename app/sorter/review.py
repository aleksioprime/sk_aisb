"""Локальная очередь фотографий классификатора. Ответ посетителя не заменяет проверку."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

from .classifier import LABELS, square

FILTERS = {
    "pending": "label IS NULL",
    "yes": "answer='yes'",
    "no": "answer='no'",
    "unanswered": "answer IS NULL AND source='sort'",
    "manual": "source='manual'",
    "different": "different=1",
    "reviewed": "label IS NOT NULL AND label!='skip'",
    "skip": "label='skip'",
    "all": "1",
}


class ReviewStore:
    """Хранить снимок и метаданные атомарно, без путей к файлам из HTTP."""

    def __init__(self, path: Path):
        self.path = path
        self.error = None
        self.enabled = False
        if path.exists():
            with self.db() as db:
                self.enabled = bool(db.execute("SELECT enabled FROM settings").fetchone()[0])

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=3)
        conn.row_factory = sqlite3.Row
        try:
            if not conn.execute("PRAGMA user_version").fetchone()[0]:
                conn.executescript("""
                    PRAGMA journal_mode=WAL;
                    BEGIN IMMEDIATE;
                    CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, enabled INTEGER);
                    INSERT OR IGNORE INTO settings VALUES (1, 0);
                    CREATE TABLE IF NOT EXISTS photos(
                        id TEXT PRIMARY KEY, created REAL, source TEXT, suggested TEXT,
                        answer TEXT, label TEXT, series TEXT, different INTEGER,
                        details TEXT, jpeg BLOB NOT NULL);
                    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, created REAL, manifest TEXT);
                    PRAGMA user_version=1;
                    COMMIT;
                """)
            with conn:
                yield conn
        finally:
            conn.close()

    def next_item(self):
        """Выдать общий для всех категорий номер, в том числе после перезапуска."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE INDEX IF NOT EXISTS photos_series ON photos(series)")
            db.execute("CREATE TABLE IF NOT EXISTS capture_counter (id INTEGER PRIMARY KEY, number INTEGER)")
            db.execute("INSERT OR IGNORE INTO capture_counter VALUES (1, 0)")
            number = db.execute("SELECT number FROM capture_counter WHERE id=1").fetchone()[0]
            # В старых наборах такие имена могли ввести вручную.
            while True:
                number += 1
                series = f"Предмет {number:03d}"
                if not db.execute("SELECT 1 FROM photos WHERE series=? LIMIT 1", (series,)).fetchone():
                    break
            db.execute("UPDATE capture_counter SET number=? WHERE id=1", (number,))
        return {"number": number, "series": series, "category": None, "shots": 0}

    def configure(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError("Нужно включить или выключить сбор")
        with self.db() as db:
            db.execute("UPDATE settings SET enabled=?", (enabled,))
        self.enabled = enabled
        self.error = None
        return {"enabled": enabled}

    def add(self, frame, suggested, details, event_id=None, series=""):
        if event_id and not self.enabled:
            return
        if suggested not in LABELS or not isinstance(series, str) or len(series) > 80:
            raise ValueError("Проверьте класс и название серии")
        import cv2

        ok, jpg = cv2.imencode(".jpg", square(frame), [cv2.IMWRITE_JPEG_QUALITY, 94])
        if not ok:
            raise RuntimeError("Не удалось сохранить снимок")
        key = event_id or uuid.uuid4().hex
        with self.db() as db:
            if self.path.stat().st_size >= 2 * 1024**3:
                raise RuntimeError("Лимит 2 ГБ исчерпан. Сбор приостановлен")
            db.execute("""INSERT INTO photos(id,created,source,suggested,series,different,details,jpeg)
                          VALUES (?,?,?,?,?,?,?,?)""",
                       (key, time.time(), "sort" if event_id else "manual", suggested, series.strip(),
                        bool(details.get("different")), json.dumps(details), jpg.tobytes()))
        self.error = None
        return key

    def feedback(self, key, answer):
        if self.path.exists():
            with self.db() as db:
                db.execute("UPDATE photos SET answer=? WHERE id=? AND source='sort' AND answer IS NULL",
                           (answer, key))

    def image(self, key):
        with self.db() as db:
            row = db.execute("SELECT jpeg FROM photos WHERE id=?", (key,)).fetchone()
            if not row:
                raise ValueError("Снимок не найден")
            return row[0]

    def review(self, key, label, series=""):
        if label not in (*LABELS, "skip", None) or not isinstance(series, str) or len(series) > 80:
            raise ValueError("Проверьте класс и название серии")
        with self.db() as db:
            if not db.execute("UPDATE photos SET label=?,series=? WHERE id=?",
                              (label, series.strip(), key)).rowcount:
                raise ValueError("Снимок не найден")
        return {"id": key, "label": label}

    def page(self, query):
        where = FILTERS[query.get("filter", "pending")]
        offset = max(0, int(query.get("offset", 0)))
        with self.db() as db:
            counts = dict(db.execute("""SELECT label,count(*) FROM photos
                                      WHERE label IS NOT NULL AND label!='skip' GROUP BY label"""))
            total = db.execute("SELECT count(*) FROM photos WHERE " + where).fetchone()[0]
            rows = db.execute("""SELECT id, created, source, suggested, answer, label, series, details
                                 FROM photos WHERE """ + where +
                              " ORDER BY created DESC LIMIT 12 OFFSET ?", (offset,))
            items = [dict(row) | {"details": json.loads(row["details"])} for row in rows]
            jobs = [dict(row) for row in db.execute(
                "SELECT id,created FROM jobs ORDER BY created DESC LIMIT 10")]
        return {"enabled": self.enabled, "counts": counts, "total": total, "items": items,
                "jobs": jobs, "error": self.error, "sizeMb": round(self.path.stat().st_size / 2**20, 1)}

    def enqueue(self):
        """Сохранить неизменяемый список принятых фотографий и их меток для ПК."""
        with self.db() as db:
            rows = db.execute("""SELECT id,label,series FROM photos WHERE label IS NOT NULL
                                 AND label!='skip' ORDER BY created""")
            manifest = [dict(row) for row in rows]
            if not manifest:
                raise ValueError("Сначала проверьте снимки")
            key = uuid.uuid4().hex
            db.execute("INSERT INTO jobs VALUES (?,?,?)", (key, time.time(), json.dumps(manifest)))
        return {"id": key, "count": len(manifest)}

    def package(self, key):
        with self.db() as db:
            row = db.execute("SELECT manifest FROM jobs WHERE id=?", (key,)).fetchone()
            if not row:
                raise ValueError("Задание не найдено")
            with tempfile.NamedTemporaryFile(prefix="umka-cls-", suffix=".zip", delete=False) as f:
                path = Path(f.name)
            try:
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr("manifest.json", row[0])
                    for item in json.loads(row[0]):
                        jpg = db.execute("SELECT jpeg FROM photos WHERE id=?", (item["id"],)).fetchone()[0]
                        archive.writestr(f'{item["label"]}/{item["id"]}.jpg', jpg)
                return path
            except Exception:
                path.unlink(missing_ok=True)
                raise
