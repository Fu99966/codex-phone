# codex座机

用实体按键给 Codex 交代任务，等目标对话结束后，桌边响三声短铃，再播报「工作已完成，请查收。」

![codex座机封面：按住说话，做完响铃](docs/images/cover.jpg)

![codex座机网页界面，使用演示数据](docs/images/ui.jpg)

按住 STM32 的 B1 说话，松开后由 Mac 上的 Whisper 转成文字。可以接着「B1 语音」聊，也可以口述或在网页选择已有的 Codex 对话。指定目标时，网页会让你核对标题和正文后再发送。任务经 Codex 转交时，本机跟踪同一任务的目标轮次，确认它成功结束并返回最终答复后才发出提示。

## 所需硬件

| 部件 | 作用 |
|---|---|
| STM32 NUCLEO-F413ZH | 通过 ST-LINK USB 连 Mac，板载 B1 用于录音控制 |
| 移远 QADP-EC200U-Arduino | J401 接 USB 供电，J308 路由到 Arduino D0/D1，经 UART 接收 AT 指令 |
| 8 Ω 扬声器 | 接 EC200U 扩展板的 J402 |
| Mac 和两根 USB 数据线 | Mac 的麦克风负责收音，电脑运行本地服务和 Codex |

![双板接线与系统架构](docs/images/wiring.jpg)

## 在 Mac 上复现

1. 连接两块板和扬声器。准备 Arduino CLI，安装 STM32duino 2.11.0 [板卡索引](https://github.com/stm32duino/BoardManagerFiles/raw/main/package_stmicroelectronics_index.json)。在仓库根目录构建座机固件，再用 ST-LINK 把生成的应用 HEX 写入白板。复用已有设备前先备份应用和配置。

   ```sh
   ELDER_FIRMWARE=codex-phone ELDER_BUILD_DIR="$PWD/build/codex-phone" sh build-target.sh
   ```

2. 安装 macOS Command Line Tools、Python 3.12，以及能访问本机 Codex 会话的 Codex 客户端。运行以下命令创建 Python 环境并编译录音程序。

   ```sh
   python3.12 -m venv build/red-phone-venv
   build/red-phone-venv/bin/python -m pip install -r codex_phone/requirements.txt
   python3.12 -m venv build/sip-lab/whisper-env
   build/sip-lab/whisper-env/bin/python -m pip install numpy pywhispercpp

   mkdir -p build/bench-microphone
   swiftc -parse-as-library codex_phone/macos_microphone.swift \
     -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist \
     -Xlinker codex_phone/macos_microphone.plist -o build/bench-microphone/dictation-recorder
   cp build/bench-microphone/dictation-recorder build/bench-microphone/recorder
   ```

   将支持中文的 [Whisper 模型文件](https://huggingface.co/ggerganov/whisper.cpp/blob/main/ggml-small-q5_1.bin) 放到 `build/bench-microphone/ggml-small-q5_1.bin`。

3. 在本机的 Codex 建立一个专用对话，参照[操作说明](codex_phone/README.md#接着b1-语音聊)配置 `~/.codex-phone/b1-thread.json`。首次使用可保留人工确认。
4. 依次运行下面两个脚本，再在本机浏览器打开 [127.0.0.1:8093](http://127.0.0.1:8093/) 并开启连续模式。首次录音时允许 macOS 麦克风访问。

   ```sh
   ./codex_phone/双板台架启动.command
   ./codex_phone/座机运行状态.command
   ```

5. 按住 B1，说「三加五等于多少，只回答数字」，再松开。网页显示答复，J402 完成响铃并播报。指定对话、跨对话转交和串口排查见[详细操作说明](codex_phone/README.md)。

## 验证范围

双板原型已跑通 B1 录音、对话投递、J402 三声短铃和中文播报。跨对话转交已对照真实会话和实板回执验证。Codex 由 Mac 联网访问，EC200U 在本版负责本地音频。原装模拟话机接入和独立 4G 联网仍待实机验证。

```sh
build/red-phone-venv/bin/python -B -m unittest discover -s codex_phone -t .
```
