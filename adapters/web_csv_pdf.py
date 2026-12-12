"""Download a CSV, wait for panel confirmation, and publish a PDF audit."""
import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from threading import Thread
from urllib.parse import urlsplit
from urllib.request import urlopen

from verify_csv import TaskPanel, amount, audit_csv

SAMPLE = b"item,amount\nA,320.10\nB,475.20\nC,454.70\n"
MAX_BYTES = 50 * 1024 * 1024


class DemoPage(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body = b'<!doctype html><title>CSV audit demo</title><h1>CSV audit demo</h1><a href="/sample.csv">Download sample CSV</a>'
            content_type = "text/html; charset=utf-8"
        elif self.path == "/sample.csv":
            body = SAMPLE
            content_type = "text/csv"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def download(url, path, panel, task):
    digest = sha256()
    received = 0
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            with urlopen(url, timeout=15) as response:
                while True:
                    panel.checkpoint(task)
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > MAX_BYTES:
                        raise ValueError("CSV 下载超过 50 MiB 上限。")
                    digest.update(chunk)
                    stream.write(chunk)
            if not received:
                raise ValueError("下载的 CSV 为空。")
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return digest.hexdigest()


def write_pdf(path, report, fingerprint, host):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen.canvas import Canvas

    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        pdf = Canvas(str(temporary), pagesize=A4)
        pdf.setTitle("CSV 核验报告")
        pdf.setFont("STSong-Light", 24)
        pdf.drawString(48, 778, "CSV 核验报告")
        pdf.line(48, 750, 547, 750)
        pdf.setFont("STSong-Light", 13)
        status = {"match": "一致", "mismatch": "有差额", "invalid": "数据无效"}
        fields = [
            ("核验结论", status[report["status"]]),
            ("来源主机", host),
            ("核验列", report["column"]),
            ("已核验行数", str(report["rows_verified"])),
            ("预期总额", report["expected"]),
            ("复算总额", report["computed"] or "无"),
            ("差额（复算减预期）", report["difference"] or "无"),
            ("源文件 SHA-256", fingerprint),
        ]
        fields.extend(report.get("extra_fields", []))
        if report["error"]:
            fields.append(("错误", report["error"]))
        y = 715
        for label, value in fields:
            pdf.drawString(48, y, label)
            value = " ".join(value.split())[:300]
            while value:
                end = min(72, len(value))
                while pdfmetrics.stringWidth(value[:end], "STSong-Light", 13) > 358:
                    end -= 1
                pdf.drawString(188, y, value[:end])
                value = value[end:]
                if value:
                    y -= 18
            y -= 38
        pdf.save()
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def run(args, url, expected):
    output = args.output.resolve(strict=True)
    panel = TaskPanel(args.session)
    task = panel.post("start", {
        "title": "网页 CSV 核验与 PDF 导出", "board": "browser",
        "phase": "下载 CSV", "target": urlsplit(url).hostname,
        "step": "读取网页提供的 CSV 下载地址", "stageSupported": True,
        "stageMode": True
    })["id"]
    source = output / f"downloaded-{task}.csv"
    pdf = output / f"csv-audit-{task}.pdf"
    csv_result = {"label": "查看下载的 CSV", "path": str(source)}

    def update(**fields):
        panel.post("update", dict(task=task, **fields))

    def switch(board):
        panel.post("switch", {"board": board, "task": task})

    try:
        fingerprint = download(url, source, panel, task)
        update(step="CSV 已下载，请查看文件并点击继续",
               confirmed=[f"已保存 {source.stat().st_size} 字节"],
               pending=["等待你确认 CSV，随后复算总额"], results=[csv_result])
        panel.finish_stage(task)
        switch("sheet")
        update(target="CSV 文件回读", phase="复算与比较", step="检查已确认的 CSV")
        if sha256(source.read_bytes()).hexdigest() != fingerprint:
            raise ValueError("下载的 CSV 已被修改，请重新开始核验。")
        report = audit_csv(source, args.column, expected, panel, task, update, confirm_header=False)
        if sha256(source.read_bytes()).hexdigest() != fingerprint:
            raise ValueError("复算期间 CSV 已被修改，请重新开始核验。")
        panel.checkpoint(task)
        switch("document")
        update(target="PDF 核验报告", phase="导出 PDF", step="写入复算结果")
        write_pdf(pdf, report, fingerprint, urlsplit(url).hostname)
        matched = report["status"] == "match"
        summary = report["error"] or (
            f"复算 {report['rows_verified']} 行，总额 {report['computed']}，差额 {report['difference']}"
        )
        update(status="completed" if matched else "failed", step=summary,
               confirmed=[summary] if not report["error"] else [],
               pending=[] if matched else ["请查看 PDF 核验报告"],
               results=[csv_result, {"label": "打开 PDF 核验报告", "path": str(pdf)}])
        return 0 if matched else 2
    except Exception:
        update(status="failed", step="流程中断", pending=["请检查适配器输出，确认文件和下载地址"])
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("output", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url")
    source.add_argument("--demo", action="store_true")
    parser.add_argument("--column", default="amount")
    parser.add_argument("--expected")
    args = parser.parse_args()
    if args.expected is None and not args.demo:
        parser.error("--url requires --expected")
    try:
        expected = amount(args.expected if args.expected is not None else "1250.00")
    except ValueError as error:
        parser.error(str(error))
    if not args.output.is_dir():
        parser.error("output must be an existing directory")
    if args.url:
        parsed = urlsplit(args.url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            parser.error("--url requires an HTTP(S) CSV link without embedded credentials")
        return run(args, args.url, expected)
    with ThreadingHTTPServer(("127.0.0.1", 0), DemoPage) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Demo page: {url}", flush=True)
        try:
            return run(args, url + "sample.csv", expected)
        finally:
            server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
