# 任务一　TCP SO_LINGER 与 ROS 2 后台服务

ROCK 4D 的 StarryOS 基线缺少 TCP `SO_LINGER`。ROS 2 Humble 的 XML-RPC 后台服务绑定监听端前设置该选项时收到 `ENOPROTOOPT (92)`，导致启动失败。

| 材料 | 内容 |
| --- | --- |
| [补丁 01](patches/01-so-linger-review.patch) | 从 `62ecd8516` 恢复到 `6b26e834b`。实现选项设置、读回、继承和连接关闭语义，包含对应 Rust 与 C 回归 |
| [补丁 02](patches/02-ros2-shutdown.patch) | 在 01 之后将代码推进到 `6b2712f82`，保留监听队列待处理连接并修复 XML-RPC 响应尾段的关闭路径 |
| [完整源码快照](source/) | 实板验收版本中全部 10 个改动文件，保持原相对路径。套接字系统回归在 [CMake 测试目录](source/test-suit/starryos/qemu/system/bugfix-tcp-so-linger/) |
| [Git bundle](source/tcp-so-linger-rk3576.bundle) | 保存完整实板验收版本的六次提交，需要原始基线作为前置对象 |
| [板端测试源码](board/ros2-linger/) | C 探针、ROS 2 两轮启停脚本、运行入口与中间件配置 |
| [实验报告](docs/实验报告.docx) | 原故障、实现细节、上板步骤和最终实测截图 |
| [验证日志](results/) | 最终版本的 StarryOS QEMU、ROCK 4D 构建、Linux 对照与 Clippy 记录。宿主机路径已占位化 |

## 选定验收版本

两个补丁按顺序使用，以下命令从 OpenCamp 根目录执行。

```bash
materials="$PWD/coursework/rock4d/01-tcp-so-linger"
git clone --single-branch --branch rk3576/integration \
  https://github.com/MF-B/tgoskits.git ../opencamp-rk3576
cd ../opencamp-rk3576
git switch --detach 62ecd851684228c990bfbb2d05ba9d8dbf5b7cb7
git apply --check "$materials/patches/01-so-linger-review.patch"
git apply "$materials/patches/01-so-linger-review.patch"
# 复现完整实板验收版时继续应用 02
git apply --check "$materials/patches/02-ros2-shutdown.patch"
git apply "$materials/patches/02-ros2-shutdown.patch"
cargo xtask starry build --preset rock-4d
```

若需要查看原始提交历史，在包含基线的仓库中导入 bundle。

```bash
git bundle verify "$materials/source/tcp-so-linger-rk3576.bundle"
git fetch "$materials/source/tcp-so-linger-rk3576.bundle" refs/heads/fix/tcp-so-linger-rk3576
git log --oneline 62ecd8516..FETCH_HEAD
```

## 测试入口与证据

- **系统回归。** 两份补丁都包含 `test-suit/starryos/qemu/system/bugfix-tcp-so-linger` 测试。测试覆盖读回和继承、正常关闭和复位、有缓冲数据时的一次性复位错误，以及背压下的并发关闭。
- **ROS 2 联测。** [板端 `run`](board/ros2-linger/run) 先运行 `bin/tcp-probe`，再执行 [verify.py](board/ros2-linger/verify.py)，逐轮检查后台服务启动、节点查询、停止和端口释放。请在准备好对应架构的 TCP 探针和 ROS 2 Humble 环境后运行。已有 Humble 环境时使用 `./run --card`，使用配套 ARM64 运行时的实测命令为 `./run --bundle`。
- **SD 卡安装记录。** [install-card.sh](board/install-card.sh) 是原卡专用安装脚本，依赖安装目录中的 `rock-4d/starryos.bin`、`ros2-linger-arm64.tar.gz` 和原始 bundle。仓库提供 [依赖清单](board/packages.tsv)、[发布包校验值](board/SHA256SUMS) 与测试源码，编译内核和第三方 ARM64 运行时从各自环境准备。原卡布局、运行步骤和实测截图写在 [实验报告](docs/实验报告.docx)。

| 版本 | 证据边界 |
| --- | --- |
| `6b26e834b` | [PR #41](https://github.com/MF-B/tgoskits/pull/41) 中的独立改动。QEMU 探针通过，ROS 2 后台服务成功启动并查到节点，停止步骤在当时的仿真中超时。该版本尚无单独上板结果 |
| `6b2712f82` | [QEMU 两轮通过日志](results/starry-qemu.log) 与 [实板报告](docs/实验报告.docx)。普通关闭的 `peer_recv/peer_send` 为 `0/1`，零等待关闭为 `-104/-32`。ROCK 4D 使用随包 ARM64 Humble 完成两轮启停 |

OpenCamp 的第一阶段 UDP 内核树保留原样。本目录的补丁已分别在指定基线上试应用，生成的树与两个原始版本一致。
