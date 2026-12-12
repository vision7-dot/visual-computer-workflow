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

## 实测：Edge 下载 UCI 数据，确认后导出 PDF

本次使用 [UCI Wine Quality 公开数据集](https://archive.ics.uci.edu/dataset/186/wine+quality)。宿主通过 Microsoft Edge 点击网页上的 **DOWNLOAD**。网站提供 ZIP，执行脚本从中提取原始的分号分隔文件 `winequality-red.csv`。

| 阶段 | Skill 与面板在实测中的作用 |
| --- | --- |
| 浏览器 | 把下载来源、原始 CSV 的查看链接和后续核验目标放进同一个任务。文件就绪后停在「等待下一阶段」，用户可先检查原始文件。 |
| 表格 | 用户点「继续下一阶段」后，沿用同一任务 ID 切换板块。执行脚本用文件哈希确认待核验 CSV 与暂停前一致，再按分号读取，复算样本行数和 `quality` 评分合计。 |
| 文档与演示 | 沿用同一任务发布 PDF。执行脚本回读报告并核对数字，面板更新完成状态，同时保留原始 CSV 与 PDF 的交付链接。 |

样本数按每条记录计 1。数据说明给出的预期为 **1,599 条**，实测 **1,599 条**，差额为 **0 条**。`quality` 评分合计为 **9,012 分**。

这次实测用宿主的 Edge 操作能力完成点击，用任务脚本处理 ZIP 和分号分隔 CSV，并复用面板的阶段控制与 PDF 导出函数。上方 `--url` 命令适用于可直接访问的 CSV 下载地址。

![本次实测 PDF 摘图，显示样本数 1599、差额 0 和质量评分合计 9012](../images/edge-uci-audit.png)
