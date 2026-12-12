# 网页 CSV 到 PDF 核验

适配器在同一个面板任务内切换「浏览器 → 表格 → 文档与演示」。CSV 保存后，面板提供文件链接并停在「继续下一阶段」。用户确认后，复用 CSV 汇总核验的十进制计算逻辑，再导出 PDF。预期总额应来自独立来源。

在技能目录安装依赖并启动面板。输出目录需预先创建，两个命令应使用同一个面板会话和输出目录。

```sh
python -m pip install reportlab
node panel/task.mjs serve ./session ./audit-output
```

在另一个终端运行合成示例，打开面板输出的网址并确认下载文件。

```sh
python adapters/web_csv_pdf.py ./session ./audit-output --demo
```

示例包含 3 行，预期与复算金额均为 1250.00，差额为 0.00。实际任务中，从网页取得可直接访问的 HTTP(S) 下载地址，再传入 `--url`、`--column` 和 `--expected`。

```sh
python adapters/web_csv_pdf.py ./session ./audit-output --url https://example.com/data.csv --column amount --expected 1250.00
```

适配器通过 HTTP 下载 UTF-8 CSV，支持 BOM，文件上限为 50 MiB。需要网页登录的来源由宿主处理下载，可改用 [本地 CSV 核验适配器](csv-audit.md)。面板显示阶段、下载文件和报告，浏览器画面与接管取决于宿主。

PDF 记录来源主机、列名、已核验行数、预期总额、复算总额、差额（复算减预期）与源文件 SHA-256。差额非零或数据无效时，面板标记失败并保留可查看的 PDF。下载失败时，面板在下载阶段显示中断。
