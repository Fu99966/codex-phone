# codex座机 · 操作说明

Codex 请求审批时，台架上的喇叭响铃。蓝色 B1 短按一次停铃并读出等待事项，再短按一次挂机。原装模拟座机可作为扩展，软件链路已测试，实体电话机尚待验证。审批在 Codex 的电脑界面或发起会话的终端中完成。

## 准备环境后运行

先按[仓库首页](../README.md)完成烧录和 Mac 环境配置。白板 ST-LINK 和黑板 J401 分别用 USB 数据线连接 Mac，打开黑板电源，8 Ω 喇叭保持接在黑板 J402。录音使用 Mac 当前选中的输入设备，可以用 Mac 内置麦克风。

打开[本机语音控制台](http://127.0.0.1:8093/)，旧页面可按 ⌘R 刷新。右上角打开「连续模式」，等显示「按住 B1 说话」。双板在线并且麦克风未录音是正常待机状态。网页打不开时双击 [座机运行状态.command](座机运行状态.command)，重新访问上面的网址。

1. 按住白板蓝色 B1 约一秒，听到提示音后对着 **Mac 的默认麦克风** 说「三加五等于多少？只回答数字」。说完松开提交。首次录音按 macOS 提示授权。
2. 也可以轻点 B1 开始，再轻点一次提交。轻点开始后长按可取消。网页上可直接点「开始录音」，说完点「说完了，提交」或取消。录音限时一分钟。
3. 未指定目标时，按本机配置发送到「B1 语音」。如果点名了对话，先在网页核对标题和正文，再点「确认发送」。点击「打开本轮对话」可以查看目标上下文。任务成功后黑板 J402 响三声短铃，随后自动说一次「工作已完成，请查收。」无需接听或挂机。完整回答在网页及本轮目标对话里查看。网页不提供审批或拨打外部电话的操作。
4. 等画面回到「按住 B1 说话」再开始下一轮。网页启动的连续模式在关闭标签页后仍会等待按键，右上角开关可停止。等按键时不录音。若开机时有单独的进度查询，程序会在查询结束后自动恢复。真实通话和审批需先处理。

网页和下面的终端入口共用一个录音服务，选一个启动即可。终端启动时请保持窗口打开，用 Ctrl+C 退出。

| 想怎么用 | 双击启动 |
|---|---|
| 播报结束后继续下一条 | [B1连续派任务.command](B1连续派任务.command) |
| 只提交一条任务，90 秒内按键开始 | [B1语音派任务.command](B1语音派任务.command) |

本机 Whisper 将临时录音转为文字，处理完删除录音。网页服务只在本机内存里保留最近一轮对话，最长显示约 10 分钟。点「清除」只清除本页显示，Codex 对话保留。

### 直接指定一个已有的 Codex 对话

- **网页手选**。在待机页点「指定对话」，按标题或项目名搜索。遇到同名对话，用项目目录和编号末六位区分。选好后只说任务正文，按 B1 或用网页录音都可以。点「恢复自动」可在录音前撤销选择。
- **直接口述**。按住 B1 说「指定聊天框为红色座机，继续整理进度」，也可说「发给红色座机，继续整理进度」。标题和任务在同一段录音里说完。
- **自动匹配**。没有手选时，可把完整标题放在句首。未指定且未匹配时沿用「B1 语音」的发送设置。

手选优先。录音开始时锁定选择，正文提到其他对话不会改投。手选和口头点名都在网页核对本轮目标和正文，点「确认发送」才投递。只生效一次，取消也会清除本轮手选。若目标改名、目录改变或失效，请重新选择。

### J402 完成提示

双板语音任务拿到非空的最终答复后，本地响三声短铃，再说「工作已完成，请查收。」。无需接听。完整结果留在网页和对应对话。直接在 Codex 桌面打字、取消、失败和空回复不会产生这组提示。审批与原装话机的回拨规则不变。

这块 EC200U 的扬声器档位已从 3 调为最高档 5。该设置保存在模组中，也影响其他外放声音。使用原有 USB AT 工具时，在已设置 ELDER_LIBUSB 的环境中运行 \`python web/quectel_usb_at.py 'AT+CLVL?'\` 查询，恢复原档用 \`'AT+CLVL=3'\`。铃音使用当前固件的 300 毫秒通、300 毫秒断节奏，在第四声之前转入语音。音量与铃音参数见[移远音频应用说明](https://quectel.com/content/uploads/2024/02/Quectel_EC200UEG915U_Series_Audio_Application_Note_V1.2.pdf)。

### B1 代转时什么时候响铃

如果 B1 用 Codex 自带的跨对话发送工具转交任务，网页显示「已转交」，可以点「打开本轮对话」查看实际目标。此时 J402 等待目标任务。只有同一任务编号下的目标轮次真正成功结束并给出最终回复，才会响铃和播报。B1 的“已通知”回执不触发完成提示。与转交无关的新回复也不触发。

本机仅观察已发生的转交，不会自动补发。一次转交观察最长 15 分钟。多目标、循环、无法核实、失败、中断或超时时请在目标对话查看状态，设备不会宣告成功。普通 B1 直接回答仍在本轮完成时提示。

说「让红色座机继续工作」也能直接进入目标确认。若句首转写不完整，程序会对“继续工作”等明确的短指令检查是否有唯一的近音候选。近音候选只作网页建议，请核对标题和正文再发送。

### 按项目称呼对话

按住 B1 说「我在红色座机这个项目上，让它继续工作」。网页应显示目标「红色座机」，正文为「继续工作」。这里查找的是已有对话的标题。带有明确项目称呼时，程序可以把读音接近的标题作为候选。先核对网页上的标题、项目目录和编号，再点「确认发送」。如果无法唯一确定目标，本轮停止发送。下次可以先手选再按 B1。

### 其他点名说法

按住 B1，听到提示音后说「在红色座机这个对话框里面，你说继续任务，完成后告诉我」，再松开。也可以说「发给小鸟游戏，帮我整理今天的开发进度」。把“小鸟游戏”替换为你在 Codex 中看到的完整标题。也可以直接以完整标题开头。建议保留“发给”，这样即使没有匹配到标题，程序也会停止提交。没有明确称呼且开头没匹配到标题时，仍按默认 B1 设置处理。

[打开本机网页](http://127.0.0.1:8093/)，核对本轮指定的标题、项目文件夹和待发送正文。可先点「打开本轮对话」查看上下文。在「核对并修改正文」框里改正转写错误。修改只影响本次要发的文字，不会改变目标对话。点「确认发送」后只投递框里的正文，沿用该对话的权限。点「取消发送」或两分钟未确认都会放弃本轮。下一轮恢复默认，想接着聊请再次点名。任何录音或按键都不能代替网页确认。

标题来自当前账号本地未归档、有名称的可交互对话，不取首条消息作为名称。标题比对忽略空格和大小写，用本机 pypinyin 按带声调的音节核对同音字。例如「红色做机」可以匹配「红色座机」。多个同音候选将停止发送。正文不做同音替换。建议说完整标题后稍作停顿，转写里的逗号、冒号或成对引号能帮助区分标题与正文。例如同时有「小鸟」和「小鸟游戏」时，“发给小鸟，游戏怎么开始”会把“游戏怎么开始”完整保留为正文。转写没有分隔时按开头匹配到的最长标题显示，请先核对再确认。同名、只有标题没有任务、目标目录不可用或复核失败均不发送。对话目录已删除时请在 Codex 里检查工作目录。标题列表只在本机内存中处理，网页仅接收本轮匹配结果。

### 接着「B1 语音」聊

默认双板入口可以与桌面专用对话绑定。未点名时转写会进入默认对话，保留上文。发送操作会使用桌面对话当前的权限，可能修改文件。默认对话的自动发送会跳过文字核对，请避免说出不希望执行的指令。网页会区分转写、排队和回复。仅在匹配到本次 B1 的成功回复后播报完成提示，失败或中断不播报。审批来电仍会响铃。若还在排队，先打开对话核实，避免重复发送。

绑定保存在本机私有目录的 `~/.codex-phone/b1-thread.json`，由 `threadId` 和对应的绝对工作目录 `cwd` 组成。将 `automatic` 设为布尔值 true 可启用自动发送。若需恢复人工确认，先关闭连续模式，把该值改为 false，再打开连续模式。没有该字段时默认人工确认。换电脑需在本地桌面新建专用对话并使用对应的 ID 和目录。依赖本机 Codex CLI 的 `queue --thread` 和 App Server 的 `thread/turns/list`。不直接写 Codex 数据库。中断或超时不会自动重发。分机、显式指定其他工作目录及未配置绑定的安装仍使用原有独立只读入口。

如果旧标签页只显示「正在连接语音服务」，按 ⌘R 刷新，检查是否显示「打开 B1 语音」或「打开本轮对话」。新版会在页面文件更新后自动刷新，录音中会等到本轮采集结束。

若按键无反应，先看「设备状态」和「运行记录」。等待黑板时检查 J401 供电及开机状态。出现「已长按」说明收到按键，松开应显示「已松开」。若网页操作能录音而按键没有变化，请检查白板 ST-LINK 数据线和蓝色 B1。若提示音后没有声音，检查 Mac 声音输入和麦克风权限。网页显示答案却没听到时，请查看运行记录中的响铃和播报回执，再检查 J402 接线。录音太短或取消后可重试。

如果提交后在等待期间多按了一次 B1，可能先听到状态播报。完成提示到达时，服务会自动结束这次单独的状态查询。正在接听其他来电、录音或识别查询时，台架会为完成提示等待最多 30 秒。

只想听铃声和中文提示时，双击 [J402双板演示.command](J402双板演示.command)。演示来电在挂机或响铃超时后自动清除，随即可以试语音任务。[本机状态页](http://127.0.0.1:8093/) 里的待审批计数只统计审批请求。可以在仓库根目录运行 `codex_phone/B1语音派任务.command --cwd /path/to/project` 指定另一个项目。

## 原视频对应操作

光谱 Spec 的[公开视频](https://www.bilibili.com/video/BV1wXga6WE4w/) 在 00:28 展示完成回拨，01:31 展示 ATA 接线，02:20 至 02:28 演示拿起说话、放回提交。本项目通过 Asterisk 录音和本机 Whisper 转写接入 Codex。视频里约 00:24 的额度查询和电话授权快捷键未接入本版。

## 双板台架

1. 保持白板、黑板及其 UART 路由。黑板的串口跳线 J308 接 Arduino D0/D1。把 8 Ω 喇叭接在黑板 J402，两块板分别接 Mac 的 USB。
2. 用 Arduino STM32 Core 2.11.0 编译专用固件。用 ST-LINK 将 HEX 写入应用区。此时白板 B1 用于台架摘挂机。需要恢复桌面陪伴盒时，烧回同一台板刷机前备份的应用镜像。烧录时保留原配置区。

   ```sh
   ELDER_FIRMWARE=codex-phone ELDER_BUILD_DIR="$PWD/build/codex-phone" sh build-target.sh
   ```

3. 在仓库根目录准备环境。以下命令适用于手动启动，已经运行台架服务时可以跳过。单块白板用 `stlink` 自动查找，重新插拔换口时无需更新串口名。

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install -r codex_phone/requirements.txt
   .venv/bin/python -m codex_phone serve --serial stlink
   ```

4. 在另一个终端模拟一次提醒，再短按 B1 两次。每次用新 ID 即可重新响铃。先注入已处理事件可测试响铃取消。单次响铃最多 20 秒。Mac 断开约 5 秒后，白板停止音频。

   ```sh
   demo_id="b1-$(date +%s)"
   .venv/bin/python -m codex_phone demo request --id "$demo_id"
   ```

   需要测响铃取消时，另开一轮响铃，再用同一 ID 执行 `python -m codex_phone demo resolved --id "$demo_id"`。运行日志中，`P RINGING` 为模组接受铃声，`P BUTTON` 为 B1 实体事件，`P SPEAKING` 和 `P SPOKEN` 分别为模组接受播报和报告播报完成。

新版白板和服务在连接时交换 `P CAPS` 和 `P CAPS SEQ`。收到支持序号的应答后，铃声、停止和播报指令及结果带有同一条指令的八位十六进制序号。迟到的旧超时或错误不会撤销新来电。连接旧固件时自动使用原格式。

### 用现有麦克风问进度

台架仍通过黑板 J402 扬声器响铃和播报。Mac 使用系统选定的声音输入。USB 麦克风插到 Mac 后，在「系统设置 → 声音 → 输入」中选它，也可以使用 Mac 内置麦克风。

短按白板 B1 接听。接听后，长按 B1 约一秒，听到 Mac 提示音后说「进度怎么样」「重播」或「结束」。首次使用时允许 macOS 的麦克风请求。每次查询录音最多四秒，由本机 Whisper 识别，答复从 J402 播报。再次短按 B1 仍是挂机。

本机台架服务使用 `build/bench-microphone/recorder` 和 `codex_phone/local-transcriber`。服务用 `--serial stlink` 识别 USB 标识为 `0483:374B` 的白板，连接同型号的多块板时需用实际串口路径指定目标板。后台服务由 [双板台架启动.command](双板台架启动.command) 启动。两个双板演示入口都会检查服务。

口述任务使用单独编译的 `build/bench-microphone/dictation-recorder`。连续模式或单次任务等待按键、设备空闲且没有排队来电时，按键或网页操作才会开始口述。固件报告 `P CAPS SEQ HOLD` 后，首次长按的 `P QUERY` 开始录音，`P RELEASE` 提交。旧版固件使用短按两次。取消或掉线时关闭套接字，不提交录音。两种录音入口均可用下面的命令重新构建。

```sh
mkdir -p build/bench-microphone
swiftc -parse-as-library codex_phone/macos_microphone.swift \
  -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist \
  -Xlinker codex_phone/macos_microphone.plist -o build/bench-microphone/dictation-recorder
cp build/bench-microphone/dictation-recorder build/bench-microphone/recorder
```

本机的 `build/sip-lab/whisper-env` 是装有 `numpy` 和 `pywhispercpp` 的 Python 3.12 环境。模型在 `build/bench-microphone/ggml-small-q5_1.bin`，可用 `CODEX_PHONE_WHISPER_MODEL` 指定其他本机模型。换 Mac 时需要重新准备这些本机依赖。[模型来源](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small-q5_1.bin)

### 网页状态

打开 [座机运行状态](http://127.0.0.1:8093/)，可以查看双板串口、响铃或摘机、待审批提醒、麦克风查询和原装座机的 Asterisk 连接及 SIP 分机注册状态。接入 ATA 后，展开「运行记录」，分机 601 应显示「已注册」。网页在本机运行，串口和录音仍由座机服务控制。需要重开页面服务时，运行 `codex_phone/座机运行状态.command`。

回拨时，显示「等待响铃确认」就可以接听。模组确认后，网页显示「响铃中」。接听后依次查看「等待播报确认」「播报中」「已播完」。若两秒后还没收到确认，网页会提示当前卡在哪一步。展开「运行记录」可以看到所捕获的指令响应时间，单位为毫秒。这个数值从 Mac 发出指令算到收到模组回执。即使显示已播完，仍要通过实听确认 J402 是否发声。

启动脚本都保存在 `codex_phone/`。

活跃任务连续 3 分钟没有新进展时，状态页会显示提示。任务恢复或结束后，提示自动消失。等待审批的时间单独计算。手动启动服务时，在 `serve` 后加 `--stall-seconds 300` 可设为 5 分钟，设为 `0` 可关闭。轻提醒只在网页和进度查询中出现。

## 接入 Codex

**已有桌面或 CLI 会话**可使用工作区 Hook。先生成配置，如果目标项目已有 `.codex/hooks.json`，将事件组并入现有文件，然后在 Codex 审查工作区 Hook 并启动新会话。

```sh
mkdir -p build
.venv/bin/python -m codex_phone hooks > build/codex-phone-hooks.json
```

Hook 将 `PermissionRequest` 转成响铃。工具完成时尽量用工具参数指纹清掉相应提醒，整轮结束时清掉余下项目。某些客户端审批事件的参数可能与执行时不同。需要逐条跟踪请求的批准、拒绝或撤销时，使用下方的专用会话。[Codex Hooks](https://learn.chatgpt.com/docs/hooks#permissionrequest)

**专用会话**通过本机已登录的 Codex CLI 启动 App Server。电话可读出 `--label` 指定的简短任务名，审批详情留在终端。确认终端展示的命令后可输入 `yes` 批准本次，直接回车可拒绝。

```sh
.venv/bin/python -m codex_phone run --cwd /path/to/project --label "开发测试" "在这里填写任务"
```

支持命令执行和文件修改类审批。请求处理或轮次结束后，电话清理对应提醒。完成、失败、取消、无进展分别可查询。局部状态保存在服务进程内，等待提醒在 5 分钟后过期。文字任务可以在 `run` 后加 `--callback` 启用完成回拨。短答案最多 34 字，按同一轮次的最终回复提取。[Codex App Server](https://learn.chatgpt.com/docs/app-server#approvals)

## 原装红座机

需要一台普通 RJ11 模拟话机、一只带 FXS 口的 SIP ATA，以及同一局域网内的 Asterisk。以 Grandstream HT801 v2 为例，电话 RJ11 接 ATA 的 FXS，ATA 网口接路由器。STM32 和 EC200U 用于双板阶段。原装座机的铃声和听筒由 ATA 与 SIP 音频链路提供。[HT801 v2](https://www.grandstream.com/products/gateways-and-atas/analog-telephone-adaptors/product/ht801v2)

### 本机启动入口

同一台 Mac 上双击 `build/原装红座机启动.command`，或在仓库根目录运行该文件。入口会选择当前局域网地址、启动已编译好的原生 Asterisk 22.12.0，并在终端显示 ATA 的 SIP Server、分机和凭证位置。分机与认证 ID 都是 `601`，分机密码保存在 `~/.codex-phone/asterisk/ata-password.txt`。

### 拿起听筒说任务，放回后等回拨

1. 保持原装座机服务运行。在状态页看到 `601 · 已注册` 后双击 [听筒连续派任务.command](听筒连续派任务.command) 或 [听筒语音派任务.command](听筒语音派任务.command)。
2. 终端就绪后拿起听筒，拨 `700`。网关支持摘机自动拨号时，可把自动拨号目标设为 `700`，拿起听筒即可接通。分机 601 和语音入口 700 用途不同。
3. 听到提示音后说任务，放下听筒提交。单次入口从启动到挂机共限 90 秒，连续入口在每次接通后才开始计算 90 秒。只接收本地 601 的来话。超时会挂断并清理录音。
4. 等原话机响铃，拿起听筒听结果。按 `1` 重播，按 `2` 后可问进度，挂回听筒或按 `0` 结束。连续入口回到待机后可再次摘机。按 Ctrl+C 停止等待。

### 单独检查听筒

在状态页确认分机 601 已注册后，另开终端，运行下面的回声测试。座机应响铃。拿起听筒说一句话，应能从听筒听到自己的声音。放回听筒即可结束。这通电话在局域网内完成。也可以按 `#` 结束回声测试。[Asterisk 回声应用](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Dialplan_Applications/Echo/)

```sh
build/asterisk-mac/prefix/sbin/asterisk -C "$HOME/.codex-phone/asterisk/etc/asterisk.conf" \
  -rx 'channel originate PJSIP/601 application Echo'
```

原装座机使用独立的事件 socket。启动 Codex 会话时，可用下列方式选择这台电话。

```sh
build/red-phone-venv/bin/python -m codex_phone --socket "$HOME/.codex-phone/analog.sock" \
  run --cwd /path/to/project --label "开发测试" "在这里填写任务"
```

拍摄时先让屏幕同时能看到终端和红色座机。启动专用会话，用一个只读测试任务触发审批，例如要求 Codex 为 `pwd` 申请一次授权。终端出现审批时先保留提示，等电话响，摘机听完播报，再挂断，最后在终端按回车拒绝。状态页上的待审批提醒应恢复为 0。要拍撤铃，另开一轮，在响铃时从终端拒绝并观察停铃。

### 使用其他 Asterisk 主机

1. 参考 `asterisk/` 中的配置，在本机 Asterisk 启用 ARI，将 HTTP 监听绑定回环，在局域网启用 PJSIP 分机 601。分别设置 ARI 密码和分机密码。保留已有配置，按实际环境合并示例。
2. ATA 的 SIP Server 指向 Asterisk 的局域网地址，SIP 用户和认证 ID 均为 `601`，密码用 PJSIP 分机密码。ATA 注册成功后，先核对一个局域网 SIP 来电的响铃、摘机、语音和挂机。
3. 给 Mac 服务提供对 Asterisk 声音目录的写权限，并让 Asterisk 能读取该目录。用自己的 ARI 凭证设置 `CODEX_PHONE_ARI_USER` 和 `CODEX_PHONE_ARI_PASSWORD`，启动座机端服务。一个事件 socket 由一个服务进程使用，启用座机端前先停下双板服务。

   ```sh
   .venv/bin/python -m codex_phone serve --ari-url http://127.0.0.1:8088/ari \
     --ari-endpoint PJSIP/601 --sounds-dir /path/to/asterisk/sounds
   ```

4. 用前面的 `demo request` 验证原装铃声。摘机后由 Mac 的中文语音合成播报。通话中按 `1` 重播，按 `0` 挂机，或直接放回听筒。确认后用真实会话再跑一遍，并记录第一声铃响和首句播报的耗时。
5. 要启用听筒语音查询，给服务加 `--transcriber /path/to/local-transcriber`。该本地程序接收 WAV 路径并把中文识别结果输出到 stdout。通话中按 `2`，听到提示音后说「进度」「重播」或「结束」，最长录 6 秒。录音处理完成后清理临时文件。[Asterisk 录音接口](https://docs.asterisk.org/Asterisk_22_Documentation/API_Documentation/Asterisk_REST_Interface/Recordings_REST_API/)

   在 Asterisk 声音目录装好自带的 `beep` 提示音。使用本机的 `whisper-cli` 时，把 `CODEX_PHONE_WHISPER_MODEL` 设为已下载的多语言模型路径，将上述参数设为 `--transcriber codex_phone/transcribe-whisper.sh`。CLI 若未加入 PATH，可用 `CODEX_PHONE_WHISPER_CLI` 指定绝对路径。脚本会将电话录音转换为 16 kHz 单声道 WAV 后在本机识别。[whisper.cpp CLI](https://github.com/ggml-org/whisper.cpp/blob/master/examples/cli/README.md)

