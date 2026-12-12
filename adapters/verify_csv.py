"""Verify a CSV column against a supplied total and publish the audit report."""
import argparse
import csv
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re
import sys
from time import monotonic
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "panel"))
from worker import TaskPanel

AMOUNT = re.compile(r"[+-]?(?:[0-9]{1,30}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})")
BATCH_SIZE = 1000


def amount(text):
    text = text.strip()
    if not AMOUNT.fullmatch(text):
        raise ValueError("预期为普通十进制数，最多 30 位整数和 12 位小数。")
    return Decimal(text)


def write_report(directory, task, report):
    path = directory / f"csv-audit-{task}.json"
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return path


def audit_csv(source, column, expected, panel, task, update, confirm_header=True):
    rows = 0
    total = Decimal(0)
    error = None
    panel.checkpoint(task)
    with source.open(encoding="utf-8-sig", newline="") as stream, localcontext() as context:
        context.prec = 80
        reader = csv.reader(stream, strict=True)
        try:
            header = next(reader, [])
            if header.count(column) != 1:
                raise ValueError("目标列必须在表头中恰好出现一次。")
            index = header.index(column)
            update(step=f"已定位「{column}」列，预期总额 {expected:f}",
                   confirmed=["列名已确认"], pending=["复算数据行"])
            if confirm_header:
                panel.finish_stage(task)
            update(phase="复算与比较", step="分批读取数据行")
            next_progress = monotonic() + 0.3
            for row in reader:
                if not row:
                    continue
                if len(row) != len(header):
                    raise ValueError(f"第 {reader.line_num} 行列数与表头不符。")
                try:
                    total += amount(row[index])
                except ValueError as bad_number:
                    raise ValueError(f"第 {reader.line_num} 行金额无效。{bad_number}") from bad_number
                rows += 1
                if rows % BATCH_SIZE == 0:
                    panel.checkpoint(task)
                    if monotonic() >= next_progress:
                        update(step=f"已复算 {rows} 行")
                        next_progress = monotonic() + 0.3
            if not rows:
                raise ValueError("CSV 没有数据行。")
            difference = total - expected
        except (csv.Error, UnicodeError, ValueError) as invalid:
            error = str(invalid)
    panel.checkpoint(task)
    matched = error is None and difference == 0
    return {
        "status": "invalid" if error else ("match" if matched else "mismatch"),
        "source": source.name, "column": column, "rows_verified": rows,
        "expected": format(expected, "f"),
        "computed": None if error else format(total, "f"),
        "difference": None if error else format(difference, "f"),
        "error": error,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--column", required=True)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--continuous", action="store_true")
    args = parser.parse_args()
    try:
        expected = amount(args.expected)
    except ValueError as error:
        parser.error(str(error))
    source = args.source.resolve(strict=True)
    output = args.output.resolve(strict=True)
    if not source.is_file() or not output.is_dir():
        parser.error("需要已有的 CSV 文件和输出目录。")

    panel = TaskPanel(args.session)
    task = panel.post("start", {
        "title": "CSV 汇总核验", "board": "sheet", "target": "CSV 文件回读",
        "phase": "读取表头", "step": "确认目标列和预期总额",
        "stageSupported": True, "stageMode": not args.continuous
    })["id"]

    def update(**fields):
        panel.post("update", dict(task=task, **fields))

    try:
        report = audit_csv(source, args.column, expected, panel, task, update)
        matched = report["status"] == "match"
        error = report["error"]
        update(phase="输出核验报告", step="写入核验结果")
        path = write_report(output, task, report)
        summary = error or f"复算 {report['rows_verified']} 行，总额 {report['computed']}，差额 {report['difference']}"
        update(status="completed" if matched else "failed", step=summary,
               confirmed=[summary] if error is None else [], pending=[] if matched else ["请检查核验报告"],
               results=[{"label": "下载 CSV 汇总核验报告", "path": str(path)}])
        return 0 if matched else 2
    except Exception as failure:
        update(status="failed", step="核验中断", pending=[str(failure)[:400]])
        raise


if __name__ == "__main__":
    sys.exit(main())
