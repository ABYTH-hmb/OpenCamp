# OpenCamp 实板开发与验收

> 在 ROCK 4D / RK3576 上支持 ROS 2 Humble 后台服务，并让 YOLO 的网球识别结果驱动小车。

| 项目 | 内容 |
| --- | --- |
| 开发者 | [ABYTH-hmb](https://github.com/ABYTH-hmb) |
| 目标平台 | ROCK 4D / RK3576，StarryOS |
| 第二阶段任务一 | TCP `SO_LINGER` 与 ROS 2 后台服务启停 |
| 第二阶段任务二 | UVC 网球识别、ROS 2 控制和 ESP32-C3 双轮跟车 |
| 第一阶段 | [ChenlongOS 的 UDP 接收缓冲区](docs/task1/README.md) |

任务一补齐 StarryOS 的 TCP 套接字选项和关闭行为，验收版本继续解决后台服务停止时的监听队列和尾段响应问题。任务二把相机采集、YOLO 推理、ROS 2 速度控制和实车底盘连起来，并在 ESP32 固件中加入独立的速度超时停车保护。

## 提交材料

| 任务 | 源代码与测试 | 文档与证据 |
| --- | --- | --- |
| 一　TCP `SO_LINGER` | [可重放补丁、内核源码和回归测试](coursework/rock4d/01-tcp-so-linger/README.md) | [实验报告（含截图）](coursework/rock4d/01-tcp-so-linger/docs/实验报告.docx)、[QEMU 和构建日志](coursework/rock4d/01-tcp-so-linger/results/) |
| 二　YOLO 实车跟随 | [24 个应用、固件补丁及测试文件](benchmarks/starry/rock-4d-ros2-follow/README.md)、[架空测试源码](coursework/rock4d/02-yolo-follow/tests/) | [验收材料入口](coursework/rock4d/02-yolo-follow/README.md)、[同轮日志](coursework/rock4d/02-yolo-follow/evidence/run-logs.zip)、[35 秒实车视频](coursework/rock4d/02-yolo-follow/evidence/tennis-follow-demo.mp4) |
| 二　汇报与答辩 | [实板步骤与话题定义](coursework/rock4d/02-yolo-follow/docs/验收说明.md) | [汇报稿](coursework/rock4d/02-yolo-follow/docs/汇报稿.docx)、[18 页 PPT](coursework/rock4d/02-yolo-follow/docs/汇报演示.pptx)、[答辩逐字稿](coursework/rock4d/02-yolo-follow/docs/答辩逐字稿.docx) |

## 基础版本

| 范围 | 仓库与基线 | 版本 |
| --- | --- | --- |
| 两项第二阶段任务 | [MF-B/tgoskits 的 RK3576 基线](https://github.com/MF-B/tgoskits/commit/62ecd851684228c990bfbb2d05ba9d8dbf5b7cb7) | `rk3576/integration`，`62ecd8516` |
| 任务一独立修复 | TCP 选项及连接关闭语义，关联 [Issue #17](https://github.com/MF-B/tgoskits/issues/17) | `6b26e834b`，[上游 PR #41](https://github.com/MF-B/tgoskits/pull/41) |
| 任务一完整实板版 | 在独立修复上补 ROS 2 停止路径 | `6b2712f82`，[本仓库 Git bundle](coursework/rock4d/01-tcp-so-linger/source/tcp-so-linger-rk3576.bundle) |
| 任务二应用 | [个人跟车提交](https://github.com/ABYTH-hmb/tgoskits/commit/0926f5dd17157f7de2c77e092a4a11bd93f61a91) | `0926f5dd1`，[个人验收 Issue #49](https://github.com/MF-B/tgoskits/issues/49) |
| 任务二固件 | [课程 ESP32 底盘协议](https://github.com/chenlongos/esp32_base_control/blob/af71268c708b4554951579f20078ed1a637397d3/PROTOCOL.md) | `af71268c` 加本项目的 [看门狗补丁](benchmarks/starry/rock-4d-ros2-follow/firmware/esp32-follow-watchdog.patch) |

OpenCamp 的默认内核树保留第一阶段的开发基线。RK3576 的 TCP 变更在 [任务一目录](coursework/rock4d/01-tcp-so-linger/) 按原始基线归档，复现时在指定基线上应用补丁。任务二的双 USB Host 测试内核、课程卡 RKNN 模型及运行库是板端依赖。

## 完成情况与关键结果

| 验证范围 | 已记录结果 |
| --- | --- |
| 任务一完整实板版 | ROCK 4D 实测 `SO_LINGER` 读回、普通 FIN 和零等待 RST。随包 ARM64 Humble 环境中的 ROS 2 后台服务完成两轮启动、节点查询、停止及重启。AArch64 StarryOS QEMU 也有两轮通过记录 |
| 任务一独立 PR 版 | QEMU 下 TCP 探针通过，后台服务能启动并查询节点。该版本仿真停止超时，完整实板结果对应上一行的完整版本 |
| 任务二回放 | 球居左和居右分别输出 `+0.24`、`−0.24 rad/s`。末条非零指令到丢球零速约 99.41 ms，停发检测的回放约 400.06 ms 发零速 |
| 任务二实车 | UVC 首帧为 1280×720。同轮日志覆盖 305.16 秒，2,343 帧检测消息中有 1,514 帧检出球，底盘确认 506 条非零指令 |
| 任务二停车 | 实车丢球时，末条非零回执至零速回执间隔 134.69 ms。架空杀掉控制进程后，约 219.2 ms 首次查到驱动解除 |

## 增量贡献

| 模块 | 实现与测试 |
| --- | --- |
| StarryOS / ax-net | 解析和读回 `struct linger`，监听连接继承选项，区分普通关闭、零等待和限时等待。回归覆盖未读数据和复位错误、发送背压、并发最终关闭 |
| ROS 2 停止路径 | 完整验收版处理已就绪连接和写半关闭的收尾，使 XML-RPC 请求能在关闭阶段返回。板端 C 探针和两轮 ROS 2 启停脚本见 [任务一板端测试](coursework/rock4d/01-tcp-so-linger/board/ros2-linger/) |
| 视觉与速度控制 | 按需取 UVC 帧，在板载 NPU 推理，将球框和采集时间发到 `/follow/detections`。控制节点在 `/follow/cmd_vel` 发布带时间戳的 `TwistStamped`，并换算左右轮速度 |
| 底盘通信与保护 | 从复合 USB 设备中选择 CDC 串口端点，查询看门狗能力后发送双轮目标。相机断流由主板发零速，速度命令失联由 ESP32 的 400 ms 独立计时器解除驱动 |
| 复现与取证 | 构建脚本、启动器、单元测试、跨进程回放、架空测试及同轮日志随任务目录提供 |

## 构建与复现

### 任务一

按 [任务一复现说明](coursework/rock4d/01-tcp-so-linger/README.md) 从指定的 RK3576 基线导入补丁。只复现 PR #41 时应用补丁 01。重现实板两轮验收版本时继续应用补丁 02。内核构建使用 `cargo xtask starry build --preset rock-4d`。

### 任务二

在有 ROS 2 Humble 的 Linux 环境里运行策略、协议测试和跨进程回放。

```bash
source /opt/ros/humble/setup.bash
cd benchmarks/starry/rock-4d-ros2-follow
python3 -m unittest -v
python3 verify_replay.py "evidence/replay-$(date +%s)"
```

实车接法、编译 ARM64 UVC 工具、底盘能力预检和启动命令见 [跟车程序说明](benchmarks/starry/rock-4d-ros2-follow/README.md) 和 [实板验收说明](coursework/rock4d/02-yolo-follow/docs/验收说明.md)。

## 待补验证

- 任务一独立 PR 版仍需补齐同版本的后台服务停止和实板完整验收。
- 任务二仍需记录运动中主动中断相机或控制 USB 后的实车行为，并核对持续为 0 的轮速反馈。现有录像和日志来自同一轮，视频缺少逐帧同步标记。
- 任务二的 305.16 秒记录来自最终打包前的同一套控制逻辑。最终提交包的启动入口已做服务器检查和回放，仍需用该包在板端复跑。

## 其他入口

- [第一阶段 UDP 任务的原始复现说明](docs/task1/README.md)
- [TGOSKits 中文项目说明](README_CN.md)
- [仓库源码许可证](LICENSE)
- [README 结构参考](https://github.com/rcore-os/tgoskits-aios-CSCC2026/blob/main/README.md)
