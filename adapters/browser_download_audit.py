"""Audit a completed browser CSV or ZIP download after one panel confirmation."""
import argparse
import csv
from decimal import Decimal, localcontext
from hashlib import sha256
from io import BytesIO, TextIOWrapper
from pathlib import Path
import sys

from pypdf import PdfReader
from urllib.parse import urlsplit
from zipfile import ZipFile

from verify_csv import TaskPanel, amount
from web_csv_pdf import MAX_BYTES, write_pdf

DELIMITERS = {"comma": ",", "semicolon": ";", "tab": "\t"}


def candidates(download):
    if download.suffix.lower() == ".csv":
        return [(download.name, download.read_bytes())]
    with ZipFile(download) as archive:
        members = [item for item in archive.infolist()
                   if not item.is_dir() and item.filename.lower().endswith(".csv")]
        if not 1 <= len(members) <= 20 or sum(item.file_size for item in members) > MAX_BYTES:
            raise ValueError("ZIP 需包含 1 至 20 个 CSV，解压后合计最多 50 MiB。")
        # Read by archive entry, never use entry names as output paths.
        return [(item.filename, archive.read(item)) for item in members]


def inspect(content, mode):
    with TextIOWrapper(BytesIO(content), encoding="utf-8-sig", newline="") as stream:
        first = stream.readline(65537)
        if len(first) > 65536:
            raise ValueError("CSV 表头过长。")
    if mode == "auto":
        counts = [len(next(csv.reader([first], delimiter=value))) if first.strip() else 0
                  for value in DELIMITERS.values()]
        if counts.count(max(counts)) > 1 and max(counts) > 1:
            raise ValueError("分隔符不明确，请指定 --delimiter。")
        mode = list(DELIMITERS)[counts.index(max(counts))]
    delimiter = DELIMITERS[mode]
    header = next(csv.reader([first], delimiter=delimiter, strict=True), [])
    if not header:
        raise ValueError("CSV 缺少表头。")
    return mode, header


def compute(content, delimiter, column, panel, task):
    count = 0
    score = Decimal(0)
    with TextIOWrapper(BytesIO(content), encoding="utf-8-sig", newline="") as stream, localcontext() as ctx:
        ctx.prec = 80
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        header = next(reader)
        index = header.index(column) if column else None
        for row in reader:
            if not row:
                continue
            if count % 1000 == 0:
                panel.checkpoint(task)
            if len(row) != len(header):
                raise ValueError(f"第 {reader.line_num} 行列数与表头不符。")
            if index is not None:
                try:
                    score += amount(row[index])
                except ValueError as error:
                    raise ValueError(f"第 {reader.line_num} 行金额或评分无效。") from error
            count += 1
        return count, score


def run(args):
    source = args.download.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() not in {".csv", ".zip"} or source.stat().st_size > MAX_BYTES:
        raise ValueError("需要一个已下载的 CSV 或 ZIP 文件，最大 50 MiB。")
    out = args.output.resolve(strict=True)
    panel = TaskPanel(args.session)
    task = panel.post("start", {
        "title": "浏览器下载 CSV 核验", "board": "browser", "target": args.browser,
        "step": "检查已下载的文件并准备核验口径", "phase": "下载交接与确认", "stageSupported": True,
    })["id"]

    def update(**fields):
        panel.post("update", dict(task=task, **fields))

    def switch(board):
        panel.post("switch", {"task": task, "board": board})

    try:
        options, inputs, links, skipped = [], [], [], []
        for name, data in candidates(source):
            label = name[:400]
            try:
                mode, header = inspect(data, args.delimiter)
                if args.sum_column and header.count(args.sum_column) != 1:
                    raise ValueError("目标列在表头中须恰好出现一次。")
            except (ValueError, UnicodeError, csv.Error) as error:
                skipped.append(f"{label}：{error}")
                continue
            copy = out / f"download-{task}-{len(inputs) + 1}.csv"
            with copy.open("xb") as stream:
                stream.write(data)
            inputs.append((copy, sha256(data).hexdigest(), mode))
            links.append({"label": f"预览 {label}", "path": str(copy)})
            checks = ["逐条统计非空数据记录，排除表头"]
            if args.expected_count is not None:
                checks.append(f"样本数预期 {args.expected_count}，来源：{args.expected_source}")
            if args.sum_column:
                checks.append(f"对「{args.sum_column}」求和" + (
                    f"，预期 {args.expected_sum:f}，来源：{args.expected_source}"
                    if args.expected_sum is not None else "，仅报告复算值"
                ))
            options.append({"label": label, "details": [
                f"分隔符：{mode}；表头：{' | '.join(header)[:600]}", *checks]})
        if not options:
            raise ValueError("下载中没有符合核验口径的 CSV。" + " ".join(skipped)[:300])
        update(step="确认文件与核验口径后，点击继续下一阶段",
               confirmed=[f"已接收 {args.browser} 下载的 {source.name}"], pending=skipped,
               results=links, review={"options": options})
        panel.checkpoint(task)
        selected = panel.read()["review"]["selected"]
        copy, fingerprint, mode = inputs[selected]
        selected_link = links[selected]
        data = copy.read_bytes()
        if sha256(data).hexdigest() != fingerprint:
            raise ValueError("待核验 CSV 已改变，请重新确认。")
        switch("sheet")
        update(phase="复算与比较", target=options[selected]["label"], step="按确认口径复算")
        count, score = compute(data, DELIMITERS[mode], args.sum_column, panel, task)
        count_diff = count - args.expected_count if args.expected_count is not None else None
        with localcontext() as ctx:
            ctx.prec = 80
            sum_diff = score - args.expected_sum if args.expected_sum is not None else None
        matched = count_diff in {None, 0} and sum_diff in {None, 0}
        if count_diff is not None:
            primary = ("样本数", str(args.expected_count), str(count), str(count_diff))
        else:
            primary = (args.sum_column, f"{args.expected_sum:f}", f"{score:f}", f"{sum_diff:f}")
        extra = [("选定文件", options[selected]["label"]), ("预期值来源", args.expected_source)]
        if args.sum_column and count_diff is not None:
            detail = f"{score:f}（仅复算）" if sum_diff is None else (
                f"{score:f}，预期 {args.expected_sum:f}，差额 {sum_diff:f}")
            extra.append((f"{args.sum_column} 合计", detail))
        panel.checkpoint(task)
        switch("document")
        update(phase="导出 PDF", target="CSV 核验报告", step="生成并回读 PDF")
        pdf = out / f"browser-csv-audit-{task}.pdf"
        write_pdf(pdf, {"status": "match" if matched else "mismatch", "column": primary[0],
                        "rows_verified": count, "expected": primary[1], "computed": primary[2],
                        "difference": primary[3], "error": None, "extra_fields": extra},
                  fingerprint, urlsplit(args.source_url).hostname)
        lines = PdfReader(pdf).pages[0].extract_text().splitlines()
        fields = zip(("预期总额", "复算总额", "差额（复算减预期）"), primary[1:])
        if any(label not in lines or lines[lines.index(label) + 1] != value for label, value in fields):
            raise ValueError("PDF 回读未找到预期核验数字。")
        summary = f"{primary[0]}实测 {primary[2]}，差额 {primary[3]}"
        if args.sum_column and count_diff is not None:
            summary += f"，{args.sum_column} 合计 {score:f}"
        update(status="completed" if matched else "failed", step=summary,
               confirmed=[summary, "已回读 PDF"], pending=[] if matched else ["请检查报告中的差额"],
               results=[selected_link, {"label": "打开 PDF 核验报告", "path": str(pdf)}])
        return 0 if matched else 2
    except Exception as error:
        update(status="failed", step="核验中断", pending=[str(error)[:400]])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("session", "download", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--browser", default="Microsoft Edge")
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--delimiter", choices=["auto", *DELIMITERS], default="auto")
    parser.add_argument("--expected-count", type=int)
    parser.add_argument("--sum-column")
    parser.add_argument("--expected-sum", type=amount)
    parser.add_argument("--expected-source", required=True)
    args = parser.parse_args()
    from reportlab.pdfgen import canvas  # Check the PDF dependency before review.
    parsed = urlsplit(args.source_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        parser.error("需要 HTTP(S) 来源网页地址。")
    if args.expected_count is None and args.expected_sum is None:
        parser.error("至少为样本数或数值合计提供一个独立预期。")
    if args.expected_sum is not None and not args.sum_column:
        parser.error("--expected-sum 需要 --sum-column。")
    if not args.expected_source.strip() or len(args.expected_source) > 220:
        parser.error("请填写不超过 220 字的预期值来源。")
    if args.expected_count is not None and args.expected_count < 0:
        parser.error("预期样本数应为非负整数。")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
