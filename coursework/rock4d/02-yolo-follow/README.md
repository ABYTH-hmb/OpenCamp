# 任务二　YOLO 识别驱动真实小车

视觉和控制在 ROCK 4D / RK3576 上并行运行。网球模型通过 RKNN 运行在板载 NPU 上，控制节点根据目标位置生成速度，经 USB CDC 发给 ESP32-C3 底盘。实车使用课程双驱动轮装配、DRV8833 和车载 7.4 V 电池。

## 代码与提交

- [跟车程序源码与运行说明](../../../benchmarks/starry/rock-4d-ros2-follow/README.md) 包含 UVC 采集、模型推理、ROS 2 话题、转向与停车策略、底盘协议、USB CDC、固件补丁、启动器、单元测试和回放数据。
- [架空测试源码](tests/) 保留单帧速度超时、双轮标定和控制进程退出用的脚本。这些脚本会向底盘发速度，按板端说明备好架空条件并确认供电可切断。用设备上的应用目录作为 Python 模块来源，`wheel_process_exit.py` 使用板端的 `/opt/rock4d-follow/run`。
- [个人提交 `0926f5dd1`](https://github.com/ABYTH-hmb/tgoskits/commit/0926f5dd17157f7de2c77e092a4a11bd93f61a91) 基于 `rk3576/integration` 的 `62ecd8516`。官方任务 [Issue #20](https://github.com/MF-B/tgoskits/issues/20) 已由 [PR #33](https://github.com/MF-B/tgoskits/pull/33) 合入，个人版本登记在 [Issue #49](https://github.com/MF-B/tgoskits/issues/49)。

## 验收材料

| 材料 | 入口 |
| --- | --- |
| 接线、话题和启动方法 | [实板验收说明](docs/验收说明.md) |
| 提交说明 | [个人验收登记](docs/个人验收登记.md) |
| USB 首帧和底盘保护 | [板端启动、相机预览和架空日志](evidence/board/) |
| 左、右、丢球、断流及模拟进程退出 | [原始回放与汇总](evidence/replay/) |
| 五分钟同轮数据 | [原始日志 ZIP](evidence/run-logs.zip)、[统计汇总](evidence/summary.json)、[帧、指令和回执对齐表](evidence/detection-command-motor-timeline.csv) |
| 实车动作 | [原片 MP4（35 秒）](evidence/tennis-follow-demo.mp4) |
| 答辩 | [汇报稿](docs/汇报稿.docx)、[带实车视频的 18 页 PPT](docs/汇报演示.pptx)、[逐页答辩稿](docs/答辩逐字稿.docx) |
| 下载校验 | [日志 ZIP 和视频 SHA-256 值](evidence/SHA256SUMS) |

## 结果与待补证据

板端双 USB 内核同时枚举到 Suyin 相机 `1e45:8022` 和 ESP32-C3 `303a:1001`，取得 1280×720 UVC 首帧。回放验证了两种转向、丢球和相机检测超时。实车同轮日志记录 305.16 秒和 506 条已确认非零命令，包含前进、双向转向、丢球及过近零速。架空环境验证了底盘独立命令超时和控制进程退出后的驱动解除。

轮速反馈在实跑中一直报 0。回执反映底盘确认的指令，实际车轮动作以同轮视频为证据。视频没有同步时间戳。运动中主动断开相机、物理断开控制 USB 的实车停车，以及用最终提交包重新取证，仍需补做。
