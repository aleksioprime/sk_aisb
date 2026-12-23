"""Подготовить проверенный набор УМКИ и дообучить классификатор на компьютере."""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sorter.classifier import LABELS, SIZE


def prepare(package, root):
    """Проверить манифест и разделить серии одного предмета целиком."""
    with zipfile.ZipFile(package) as archive:
        groups = {label: defaultdict(list) for label in LABELS}
        series_labels = {}
        ids = set()
        for row in json.loads(archive.read("manifest.json")):
            key, label = row["id"], row["label"]
            if label not in LABELS or not re.fullmatch("[0-9a-f]{32}", key) or key in ids:
                raise ValueError("Некорректный класс или идентификатор снимка")
            ids.add(key)
            series = row.get("series") or key
            if series_labels.setdefault(series, label) != label:
                raise ValueError(f"У серии {series} разные метки. Проверьте снимки")
            groups[label][series].append(key)
        missing = [label for label, series in groups.items() if len(series) < 3]
        if missing:
            raise ValueError("Нужно минимум три серии для каждого класса. Недостаточно для " + ", ".join(missing))
        for label, series in groups.items():
            ordered = sorted(series, key=lambda x: hashlib.sha256(x.encode()).digest())
            n = max(1, round(len(series) * 0.15))
            for i, group in enumerate(ordered):
                split = "test" if i < n else "val" if i < n * 2 else "train"
                folder = root / split / label
                folder.mkdir(parents=True, exist_ok=True)
                for key in series[group]:
                    photo = archive.getinfo(f"{label}/{key}.jpg")
                    if photo.file_size > 32 * 1024**2:
                        raise ValueError("Снимок слишком большой")
                    (folder / (key + ".jpg")).write_bytes(archive.read(photo))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--model", default="yolo11n-cls.pt", help="Предобученная модель или собственный best.pt")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--device", help="Например, cpu или 0")
    parser.add_argument("--output", type=Path, default=Path("runs/umka"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="umka-training-") as tmp:
        root = Path(tmp)
        prepare(args.archive, root)
        from ultralytics import YOLO
        model = YOLO(args.model)
        if model.task != "classify":
            raise ValueError("Для дообучения требуется классификатор")
        model.train(data=str(root), imgsz=SIZE, epochs=args.epochs, batch=args.batch,
                    device=args.device, project=str(args.output.resolve()), name="classifier",
                    workers=0, scale=0.0, erasing=0.0, auto_augment=None, seed=42)
        best = model.trainer.best
        trained = YOLO(str(best))
        if sorted(trained.names.values()) != sorted(LABELS):
            raise ValueError("Проверьте классы обученной модели")
        trained.val(data=str(root), split="test", imgsz=SIZE, workers=0, device=args.device,
                    project=str(args.output.resolve()), name="test")
        print("Проверенные веса:", best)


if __name__ == "__main__":
    main()
