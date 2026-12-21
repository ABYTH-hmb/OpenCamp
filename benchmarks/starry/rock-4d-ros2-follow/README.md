# ROCK 4D ROS 2 视觉跟车

本应用对应课程实板任务 5。视觉节点在 RK3576 上采集 UVC 图像并执行 YOLOv8，控制节点根据目标横向位置生成速度指令。开发起点为 `MF-B:rk3576/integration` 的 `62ecd851684228c990bfbb2d05ba9d8dbf5b7cb7`。USB Host 属于前置任务 11。实车运行使用可同时枚举相机与底盘的双 USB Host 测试内核，启动记录的标记为 `ROCK_PEER_E49EE2BB8`。 [视觉跟车 #20](https://github.com/MF-B/tgoskits/issues/20) · [USB 首帧 #7](https://github.com/MF-B/tgoskits/issues/7) · [USB 驱动 #8](https://github.com/MF-B/tgoskits/pull/8)

## 1. 识别与控制

实车使用课程 SD 卡已有的 RK3576 单类网球 RKNN 模型，在 NPU 0 推理并解码三组 FP16 检测头。`vision.Detector` 同时提供固定尺寸的 COCO YOLOv8 ONNX 调试入口。StarryOS 通过 `uvc_mjpeg` 读取 usbfs，Linux 调试可通过 V4L2 读取。StarryOS 视觉节点按需请求最新帧，使用 libuvc 记录的帧接收完成时间计算时效。退出时关闭请求管道，采集程序释放 USB 接口。

### 1.1 节点与消息

两个板端 ROS 2 节点通过 Humble 的默认消息类型通信。解析、速度限幅和时间有效性集中在 `Detection.parse`、`velocity` 和 `Controller`。

| 节点 | 话题 | 消息 | 字段 |
| --- | --- | --- | --- |
| `rock4d_follow_tennis_rknn`，调试入口为 `rock4d_follow_vision` | `/follow/detections` | `std_msgs/msg/String` | JSON 的 `captured_ns` 和 `target`，目标含归一化的 `center_x`、`width`、`confidence`，空目标为 `null` |
| `rock4d_follow_controller` | `/follow/cmd_vel` | `geometry_msgs/msg/TwistStamped` | `header.stamp`、`base_link`、`linear.x`（m/s）和 `angular.z`（rad/s） |

坐标正方向遵循 ROS 约定。目标居左时角速度为正，居右时为负。目标接近中线时前进，偏差大时原地转向。目标过近、检测置信度不足和目标消失时发零速。数据队列深度为 1，控制节点忽略过期或倒序帧。 [Humble 发布与订阅](https://github.com/ros2/ros2_documentation/blob/humble/source/Tutorials/Beginner-Client-Libraries/Writing-A-Simple-Py-Publisher-And-Subscriber.rst) · [Twist 定义](https://github.com/ros2/common_interfaces/blob/humble/geometry_msgs/msg/Twist.msg)

### 1.2 超时与控制权

`Controller.tick` 按最后一帧的剩余有效时间计时，默认 400 ms 内没有新鲜帧就下发零速。有效包丢失、主机崩溃和 UART 断线仍需底盘侧处理。固件补丁在 ESP32 的循环内独立看守双轮速度，最后一个合法的非零速度帧 400 ms 后清零两路 PWM。状态查询和心跳不续期。

```mermaid
flowchart LR
  A[USB UVC] --> B[视觉节点 YOLO]
  B -->|检测与采集时间| C[控制节点]
  C -->|速度与时间| D[联调日志]
  C -->|USB CDC 或 115200 8N1 UART| E[ESP32-C3 速度超时]
  E -->|双路速度| F[电机与编码器]
  E -->|应答和 RPM| D
```

`MotorSink` 在初始化前读取 `0x33` 能力响应，要求固件明确报告速度看门狗版本和时限。UART 读写有截止时间，链路失败时控制进程退出，由固件处理未到达的停车帧。恢复时重启节点并重新执行能力检查。软件记录的零速时刻和实际轮端停止时刻分别取证。

## 2. 服务端回放与构建

宿主机使用 `/opt/ros/humble` 的 Python 3.10 运行 ROS 2 节点。模型导出可在已有的 Conda `vision` 环境完成。调试时复用同一套计算速度和消息处理逻辑，模拟底盘只记录动作请求。

### 2.1 回放验证

在本目录运行单元测试和 Humble 跨进程回放。回放加载带时间偏移的左、右、消失夹具，随后停发检测模拟断流。另一路用 SIGKILL 结束控制节点，确认独立的模拟底盘订阅器在无零速消息时归零。

```bash
source /opt/ros/humble/setup.bash
python3 -m unittest -v
python3 verify_replay.py evidence/replay-$(date +%s)
```

`verify_replay.py` 通过 `captured_ns` 对齐检测和控制日志，通过 `command_ns` 对齐控制命令和底盘记录。视觉节点的实际 JSONL 输出也可用于后续回放。手工运行 `./run control` 后，在另一终端运行 `./run replay recordings/left-right-lost.jsonl` 或传入录制日志。

### 2.2 推理与采集产物

YOLOv8n 使用 Ultralytics 提供的 COCO 权重，验收跟随类别为 32（sports ball）。测试使用 `imgsz=320`、ONNX opset 12 和 OpenCV 4.11.0。网络模型由外部环境准备，部署目录使用 `yolov8n.onnx`。视觉节点可通过 `--inference-threads` 指定 OpenCV 线程数，默认按可见 CPU 数量取最多 8 线程。调试闭环不依赖 ROS 2 daemon。

```bash
# 在已安装 Ultralytics、ONNX 和 PyTorch 的 Conda 环境运行
yolo export model=yolov8n.pt format=onnx imgsz=320 opset=12 simplify=False device=cpu
# 构建 ARM64 静态 UVC 采集工具，验证时使用 Zig 0.14.1
bash uvc/build-aarch64.sh
```

`uvc/build-aarch64.sh` 使用 libuvc 0.0.7 和 libusb 1.0.28，通过静态链接生成 `build/uvc_mjpeg-aarch64`。部署目录中的 `run` 会加载随包 ARM64 Humble 和 OpenCV，已有 Humble 与 OpenCV 的板端也可直接运行源文件。

## 3. 板端验收

先在 ROCK 4D 上确认相机首帧和双节点回放，再核对底盘型号、供电、轮径、两驱动通道方向与反馈。初次验证轮端动作时架空车轮并保留物理断电方式。

### 3.1 相机首帧

用具备 USB Host 修复的内核启动 ROCK 4D，将相机插入上层 USB 3.0 Type-A 口。启动日志保留 `usbfs: discovered` 和实际 VID:PID。以下命令中的 `1e45:8022` 是课程样机的取值，实际验收使用本机枚举值。

```sh
cd /opt/rock4d-follow
ls /dev/bus/usb
./uvc_mjpeg 1e45 8022 1280 720 30 --one > /tmp/first.jpg
wc -c /tmp/first.jpg
```

保留 `UVC_FIRST_FRAME`、实际 VID/PID、分辨率、JPEG 字节数及 `elapsed_ms`。首次使用时还应在宿主机解码保存的 JPEG，确认它是完整画面。

### 3.2 底盘协议与供电

用户确认底盘控制器为 ESP32-C3，软件以课程固件提交 `af71268c708b4554951579f20078ed1a637397d3` 的双通道 UART 协议为参考。该版本已移除断连保护，`firmware/esp32-follow-watchdog.patch` 为本例增加独立速度超时。双轮命令 `0x13` 使用两个大端有符号值，课程实现将 ±100 映射到 ±150 RPM。适配后固件只接受 ±40 以内的双轮目标，并在超时后将两路输出归零。 [课程 UART 协议](https://github.com/chenlongos/esp32_base_control/blob/af71268c708b4554951579f20078ed1a637397d3/PROTOCOL.md)

ROCK 4D 的 Pin 8/10 是 Tabby 调试 UART0，不接底盘控制线。可使用基线驱动支持的 CP210x（`10c4:ea60`）提供独立 UART，插到已经验证可枚举的 Host 通路，根据板端实际设备名使用 `/dev/ttyUSB0`。同时使用相机和转接器前先确认两者能并发枚举。ESP32-C3 的实际 RX、TX 和 GND 按扩展板标注与课程硬件核对，交叉连接 TX/RX 并共地。逻辑线使用相容电平，不接转接器 VCC。主板和电机电源按各自规格接入。 [ROCK 4D 调试串口](https://docs.radxa.com/rock4/rock4d/system-config/uart_debug)

实测设备为课程双驱动轮小车，采用 ESP32-C3、DRV8833 和车载 7.4 V Li-Po。实测配置见 `chassis.rock4d-training.json`。M0 驱动右轮，M1 驱动左轮，两路正值对应前进。使用其他装配时，从 `chassis.example.json` 填写实际设备、电机映射、方向、PPR、PWM 频率、轮径、轮距和上限。首次接线和能力调查时保持驱动停止，并保留整车断电方式。补丁以固定课程固件提交为输入，在该固件仓库运行下面的应用和编译步骤。

```bash
git checkout af71268c708b4554951579f20078ed1a637397d3
git apply --unidiff-zero --check /path/to/firmware/esp32-follow-watchdog.patch
git apply --unidiff-zero /path/to/firmware/esp32-follow-watchdog.patch
arduino-cli compile --fqbn esp32:esp32:esp32c3 arduino/base_control
```

已经备份并确认板卡型号、引脚和供电后，再通过经过确认的串口刷入对应固件。上位机正式连接前运行 `./run uart-info /dev/ttyUSB0`，核对只读能力探测返回 `watchdog_ms=400`。旧固件能力检查不通过时，UART 模式不会发送初始化和运动命令。

### 原生 USB CDC

ESP32-C3 的 USB-C 口接到已启用的 ROCK 4D USB Host，应用通过 USBFS 的 CDC 数据端点收发同一套底盘协议。固件补丁根据 Arduino 的 USB CDC On Boot 选项选择通信口。按上文固定提交应用补丁后，原生 USB CDC 版本的构建命令如下。默认的 UART 构建继续使用上文命令。

```bash
arduino-cli compile --fqbn esp32:esp32:esp32c3:CDCOnBoot=cdc arduino/base_control
```
板上出现 `303a:1001` 后，可以先只读查询状态：

```sh
./run cdc-info
./run cdc-info --check-watchdog
```

默认按 VID/PID 选择唯一设备。设备总线号变化或连接多台 ESP32-C3 时，可明确指定 `/dev/bus/usb/NNN/NNN`。只有状态查询和固件超时能力检查都通过后，才用包含实车标定的配置启动控制节点。配置中的 `device` 写 `auto` 或实际 USBFS 路径：

```sh
./run control --cdc-config ./chassis.json
```

双口实测应在持续取流时同步查看板上两路外设和 CDC 回包。底盘固件的独立超时检查与 UART 模式相同。

### 3.3 双节点运行与取证

部署目录需包含 `uvc_mjpeg`、Humble 和 OpenCV 运行环境。课程 SD 卡的 `/opt/rk3576-npu-demo/` 提供 `librknnrt.so` 以及 `tennis-rk3576-heads-fp16.rknn`。实测模型 SHA-256 为 `e4f2271ed9de903164776e8dc73e4cd8370275a1026f40245fede7c5f4fc3835`。应用使用原卡模型，权重随课程卡获取。

先运行 12 秒预览，确认真实相机有帧和 ROS 2 有速度日志。预览访问底盘状态查询接口，控制节点只向 ROS 2 话题发布速度。

```sh
cd /opt/rock4d-follow
mkdir -p evidence
preview=$(mktemp -d "$PWD/evidence/preview.XXXXXX")
./run floor-demo --preview "$preview" > "$preview/runner.log" 2>&1
```

确认底盘方向、空旷场地、车载电源和可立即操作的总开关后再运行实车模式。60 秒倒计时用于移除电脑调试线和准备录像。相机开启后先保留连续至少 1.5 秒的无球画面，再摆球。球框达到画面宽度的 28% 时控制节点输出零速。实车采集窗口由第一帧起计 305 秒。在终端按 Ctrl+C 或在本轮目录创建 `cancel` 可以提前结束。控制节点退出时尝试下发零速，底盘固件独立处理未到达的停车帧。

```sh
trial=$(mktemp -d "$PWD/evidence/trial.XXXXXX")
./run floor-demo --follow --chassis-config ./chassis.rock4d-training.json "$trial" \
  > "$trial/runner.log" 2>&1
```

按 `captured_ns` 对齐视觉与控制，按 `command_ns` 对齐速度、USB CDC 回执和 `wheel_rpm`。录像开头保留场次与同步标记，并拍到目标和车轮。输出字段 `linear_x` 和 `angular_z` 表示请求速度，`base_uart` 在 USB CDC 和 UART 两种接线下都记录底盘回执。编码器在实测中持续报告 0，实际轮端动作由实车录像提供证据。

最终实车轮向配置下，日志覆盖 305.16 秒，包含前进和双向转向的指令与回执。丢球到零速回执的示例间隔为 134.69 ms，从最后一次非零速度回执起计。另有回放的检测消息超时记录和架空的控制进程退出记录。实车连续运行结束前已经处于零速，运动中相机断流停车尚待实车补证。

## 4. 提交范围

本分支只对应 Issue #20。USB Host 依赖沿用已合入的 PR #8，PR #15 提供同题参考和他人实测。机器本地的 `build/`、`evidence/`、模型、第三方运行库与实车录像属于验收产物。代码提交包含可复用的运行入口、回放、测试与固件补丁。板端结果以当前小车实测为准。 [贡献指南](https://github.com/MF-B/tgoskits/blob/dev/docs/community/contributing.md) · [同题参考 PR #15](https://github.com/MF-B/tgoskits/pull/15)
