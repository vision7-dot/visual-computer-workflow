# 面板接口

需要 Node.js 20 或更新版。以下 PowerShell 示例从技能目录执行。为每条任务链选用独立可写会话目录，跨轮保留目录和服务进程。第三个参数是允许从面板下载交付物的本地目录。

```powershell
node panel/task.mjs serve "C:/path/to/work/session" "C:/path/to/outputs"
```

在持续运行的 shell 中启动。打开终端打印的回环 URL，按用户需要展示或把链接交给用户。服务仅监听 127.0.0.1，URL 包含会话访问标识。会话目录保存状态、截图和代理凭据。服务停掉后可用原目录重启，执行中的任务变为等待核对。每个目录使用一个服务进程。

另一个 shell 使用同一会话目录。Windows PowerShell 5.1 通过标准输入发送中文前设置 `$OutputEncoding = [System.Text.UTF8Encoding]::new($false)`。

```powershell
$session = "C:/path/to/work/session"
'{"title":"核对销售汇总","board":"browser","target":"销售报表页","step":"打开报表页","pending":["核对总额"]}' |
  node panel/task.mjs start $session
node panel/task.mjs read $session
node panel/task.mjs view $session sheet
node panel/task.mjs switch $session sheet
'{"target":"汇总副本","step":"核对完成","confirmed":["逐行核算总额为 1250"],"pending":[],"status":"completed","results":[{"label":"汇总表","path":"C:/path/to/outputs/summary.xlsx"}]}' |
  node panel/task.mjs update $session
```

- `view` 仅切换显示。新阶段用 `switch` 更新执行板块并跟随显示；切换后更新目标和步骤。 `read` 返回共享状态。
- `update` 只修改提供的字段。数组整组替换，新增一项前先读取已存项。可更新 `target`、`step`、`confirmed`、`pending`、`files`、`results`、`status`、`handoff` 和 `takeover`。结果使用 `{label,path}` 或 `{label,url}`。本地路径必须已存在且位于启动时指定的可下载目录；`files` 仅用于显示路径。状态为 `running`、`waiting`、`completed`、`failed`。
- 截图文件可用时执行 `node panel/task.mjs capture $session browser "C:/path/to/view.jpg" "报表页"`。仅能取得截图字节时，在面板当前执行板块展开「导入宿主截图」，将字节编码为 Base64，通过文档化浏览器定位器填入并点击「更新截图」。不要把完整编码打印在对话中。
- 宿主提供可在本机浏览器直接播放的实际实时媒体 URL 时，向 `live` 命令输入 JSON，字段为 `board`、`target`、`url`。HTTPS 或本机回环 HTTP 可用。清除实时源时传入同一板块、画面目标和空 URL。保留最近截图作为回退。用面板验证源确实在播放。
- 面板的「暂停」「继续」修改 `paused`。在新操作前读取状态；为真时停止发新操作，周期性读取或等待用户说继续。面板不会打断进行中的宿主调用。
- 仅在目标支持原生接管时设置 `handoff:"browser"` 或 `handoff:"desktop"`。面板接管按钮把 `takeover` 写为 `requested`。接手前写入 `status:"waiting"`、`takeover:"manual"` 和具体动作，随后调用目标宿主的原生交接接口。按宿主规则交接及等待，收到交回后刷新实际画面，再写入 `takeover:"none"` 和 `status:"running"`。调用报错时在面板明确记录并关闭该入口。需要按宿主规则强制接管时可直接执行相同流程，无需先点击面板。


## 可见进度与暂停

面板随本机会话事件更新状态；支持宿主实时媒体源的会话可显示实时画面，其他会话按主要变化更新截图。用 update 的可选 phase 字段记录当前主要阶段，例如「布置课桌」。step 适合短时状态和进度计数。最近阶段保留十条，重复提交同一板块的同名阶段不会重复计数。

用户点暂停后，面板先显示「正在暂停」。执行者到达下一批次边界，并针对当前任务和暂停请求调用 pause-ack 后，面板才显示「已暂停」。Python 执行器可直接调用 TaskPanel.checkpoint；等待期间保持暂停，继续后会重新读取任务状态。其他执行器在到达安全边界后可提交 agent/pause-ack，参数 task 和 request 分别取自当前状态的 id 和 pauseRequest。每批次完成后及时回读，耗时较长的工作拆为短批次。连接中断时先停止发出新操作，重连后核对实际工作结果。

执行器在 start 时用 stageSupported:true 声明支持阶段等待，stageMode:true 可默认开启。用户可随时切换「按阶段继续」。阶段完成并更新截图和进度后，调用 TaskPanel.finish_stage(task_id)，或提交 agent/stage-finished 后调用普通检查点。按阶段等待时显示「继续下一阶段」。切换为连续模式后点继续，可从当前阶段恢复。

## 回看与断线恢复

发布阶段时先更新 phase，再对当前板块和目标提交截图，面板会把这张图关联到该阶段。点「最近阶段」里的阶段可回看截图，点「返回当前画面」恢复跟随。阶段缺图时，当前画面会注明尚未更新，历史列表也会标明哪一步缺图。

使用独立的阶段工作副本保存恢复点。保存后由应用回读并核对进度，再向 save-point 提交 task、path 和 cursor。path 必须是会话目录内的已保存文件，cursor 应明确已完成阶段或下一批次位置。Python 可调用 TaskPanel.save_point。CLI 也可用 node panel/task.mjs save-point SESSION_DIR 接收 JSON。在阶段边界或准备交接时保存，以控制开销。保留先前副本，直到新恢复点写入成功。

重连后读取状态中的 recovery。打开同一个工作副本，用应用工具核对实际进度，然后向 recover 提交 task 和 verified，或调用 TaskPanel.recover。面板会校验文件内容与保存时一致，随后停在等待继续的状态。执行器要按自己的 cursor 接续，并在发出任何新动作前执行 checkpoint。恢复命令处理面板状态，实际打开文件和跳转到批次由应用适配器负责。
