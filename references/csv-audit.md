# CSV 汇总核验

核验 UTF-8 CSV 中一个金额列。传入从报表读取的独立预期总额，并使用专门的输出目录。需要 Node.js 20 和 Python 3.9 或更新版。

```text
mkdir workflow-output
node panel/task.mjs serve workflow-session workflow-output
```

CSV 示例：

```csv
item,amount
A,320.10
B,475.20
C,454.70
```

在另一终端中运行：

```text
python adapters/verify_csv.py workflow-session example.csv workflow-output --column amount --expected 1250.00
```

面板先显示目标列及预期金额，点「继续下一阶段」后才复算。复算期间每处理 1,000 条数据检查一次暂停，写报告前也会检查。加 `--continuous` 可跳过阶段等待，仍支持手动暂停。

报告包含已核对行数、预期总额、复算总额和差额。金额使用十进制精确相加。支持 UTF-8 BOM、带引号字段、负数和小数。汇总行应先从明细中分离，作为 `--expected` 提供。空值、千分位、重复目标列、空明细和坏行会出具无效报告。金额不一致也会保留报告，两种情况退出码均为 2。
