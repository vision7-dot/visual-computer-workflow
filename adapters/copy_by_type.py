"""Copy top-level files by extension with panel approval and content verification."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "panel"))
from worker import TaskPanel


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def save_report(path, rows):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(rows, stream, ensure_ascii=False, indent=2)
        except Exception:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def plan(source, destination):
    rows = []
    for entry in sorted(source.iterdir()):
        if entry.is_symlink() or not entry.is_file():
            continue
        suffix = entry.suffix.lower().removeprefix(".")
        group = suffix if suffix.isascii() and suffix.isalnum() else "other"
        folder = destination / group
        target = folder / entry.name
        if folder.resolve() != folder or target.exists() or target.is_symlink():
            raise FileExistsError(f"目标已有文件或目录重定向：{target}")
        rows.append({"source": str(entry), "target": str(target), "status": "planned"})
    if not rows:
        raise ValueError("源目录没有可复制的普通文件。")
    return rows


def copy_verified(row):
    source, target = Path(row["source"]), Path(row["target"])
    if source.resolve() != source or target.parent.resolve() != target.parent:
        raise ValueError("源或目标目录已重定向。")
    target.parent.mkdir(exist_ok=True)
    if target.parent.resolve() != target.parent:
        raise ValueError("目标目录已重定向。")
    with NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        expected = digest(source)
        shutil.copyfile(source, temporary)
        actual = digest(temporary)
        if expected != actual or digest(source) != expected:
            raise IOError(f"复制时源文件发生变化：{source.name}")
        # Link a complete file into place atomically. Existing targets are never replaced.
        os.link(temporary, target)
        return {"sha256": actual, "size": target.stat().st_size, "status": "verified"}
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    destination = args.destination.resolve(strict=True)
    if not source.is_dir() or not destination.is_dir():
        parser.error("源和目标必须是已存在的目录。")
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        parser.error("源和目标须为互不包含的目录。")

    rows = plan(source, destination)
    panel = TaskPanel(args.session)
    task = panel.post("start", {
        "title": "按类型复制并校验文件", "board": "files",
        "target": "本地文件系统 · 数据回读",
        "phase": "预览复制清单", "step": f"待确认 {len(rows)} 个文件",
        "stageSupported": True, "stageMode": True,
    })["id"]
    report = destination / f"copy-report-{task}.json"
    results = [{"label": "复制清单与验证报告", "path": str(report)}]

    def update(**fields):
        panel.post("update", {"task": task, **fields})

    done = 0
    try:
        save_report(report, rows)
        update(results=results, pending=["请核对复制清单后继续"])
        panel.finish_stage(task)

        update(phase="分批复制并核验", pending=[])
        for row in rows:
            panel.checkpoint(task)
            row.update(copy_verified(row))
            done += 1
            if done % 8 == 0 or done == len(rows):
                save_report(report, rows)
                update(step=f"已校验 {done}/{len(rows)} 个文件",
                       confirmed=[f"通过 SHA-256 校验 {done} 个文件"])
        update(phase="交付核验报告", step="复制核对完成", status="completed",
               confirmed=[f"全部 {done} 个文件与源文件的 SHA-256 一致"])
    except Exception as error:
        if report.is_file():
            save_report(report, rows)
        try:
            update(status="failed", step=f"已核对 {done}/{len(rows)} 个文件",
                   pending=[str(error)[:400]])
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
