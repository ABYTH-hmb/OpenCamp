<h1 align="center">TGOSKits</h1>

<p align="center">An integrated Rust workspace for operating system and virtualization development</p>

<div align="center">

[![Build & Test](https://github.com/rcore-os/tgoskits/actions/workflows/ci.yml/badge.svg)](https://github.com/rcore-os/tgoskits/actions/workflows/ci.yml)
[![Nightly Benchmarks](https://img.shields.io/badge/nightly-benchmarks-blueviolet.svg)](https://rcore-os.cn/tgoskits/benchmark/)
[![Rust](https://img.shields.io/badge/edition-2024-orange.svg)](https://www.rust-lang.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](./LICENSE)

</div>

English | [中文](README_CN.md)

## 0. 第一阶段任务一

第一阶段在 `MF-B/tgoskits` 的 `ee5248cdf` 基线上修复 ChenlongOS 的普通 IPv4 UDP 套接字，使 `SO_RCVBUF` 能独立调整接收容量。代码和回归测试见[修复提交 `16e3f10ed`](https://github.com/ABYTH-hmb/OpenCamp/commit/16e3f10ede764c9857d4d634d09c260f0197cd8a)。提交材料包含[带截图的实验报告](docs/task1/任务一——UDP接收缓冲区按套接字生效实验报告.docx)和[可应用到基线的补丁](docs/task1/task1-udp-rcvbuf.patch)。

### 0.1 复现命令

在 Linux 宿主机安装 Python 3 和 Rustup 后，从仓库根目录运行回环对照脚本。仓库的 `rust-toolchain.toml` 固定了 `nightly-2026-11-13`。

```bash
git clone https://github.com/ABYTH-hmb/OpenCamp.git
cd OpenCamp
python3 scripts/task1_udp_rcvbuf_linux.py
```

提交 `dd3e4540e` 包含回归测试和原接收实现。用独立工作树复现两档都读回 64 KiB，预期该项测试的容量断言失败。

```bash
git worktree add --detach ../OpenCamp-task1-before dd3e4540ecf61470e328988f9f02d3db4a1049fc
(cd ../OpenCamp-task1-before && cargo test --locked -p ax-net --features host-test --lib udp_receive_capacity -- --nocapture)
```

在当前仓库根目录先执行两项 UDP 回归，再执行完整的 `ax-net` 宿主单测。

```bash
cargo test --locked -p ax-net --features host-test --lib udp_receive_capacity -- --nocapture
cargo test --locked -p ax-net --features host-test --lib
```

### 0.2 测试结果

Linux 对照使用 `6.8.0-149-generic` 的回环接口。ChenlongOS 使用 `ax-net` 的宿主内存网卡。每档发送同一批 192 个带序号的 UDP 报文，每个报文的有效载荷为 1,024 字节。接收端均在发送结束后才开始读取。

| 环境 | 请求值 | 读回值 | 实收报文 | 实收有效载荷 |
| --- | ---: | ---: | ---: | ---: |
| Linux 回环 | 8 KiB | 16 KiB | 8 | 8,192 B |
| Linux 回环 | 128 KiB | 256 KiB | 114 | 116,736 B |
| ChenlongOS 修改前 | 8 KiB | 64 KiB | 64 | 65,536 B |
| ChenlongOS 修改前 | 128 KiB | 64 KiB | 64 | 65,536 B |
| ChenlongOS 修改后 | 8 KiB | 16 KiB | 16 | 16,384 B |
| ChenlongOS 修改后 | 128 KiB | 256 KiB | 192 | 196,608 B |

修复后，把小档请求临时改为 16 KiB 时，小档读回 32 KiB，大档仍读回 256 KiB。把已排队 192 个报文的大档缩至 16 KiB 后，新报文在队列超限时被丢弃，192 个旧报文的顺序和内容完整保留。读空后重发同一批报文，实收 16 个。Linux 对照缩容时保留 114 个旧报文，读空重发后实收 8 个。Linux 的接收限额还计入内核报文开销，因此实收数量与 `ax-net` 的载荷计数不同。

两项 UDP 回归均通过。完整宿主单测结果为 **171 通过、0 失败、0 忽略**。本次运行验证覆盖 Linux 回环和 `ax-net` 宿主接收路径。额外的 Clippy 检查中，8 个裸机目标与功能组合通过，宿主测试配置在基线已有的 `router.rs:2583` 报出 `collapsible_if`。

### 0.3 实现说明

原先 `GeneralOptions::set_option_inner` 对 `ReceiveBuffer` 返回成功，接收路径仍使用 `UdpSocket::new` 创建的 64 KiB `PacketBuffer`，读回的是同一常量。修复后，`UdpSocket::set_option_inner` 在通用分支之前处理 `ReceiveBuffer`，将非负请求截到 212,992 字节后翻倍，生效值最低为 2,304 字节，最高为 425,984 字节。`get_option_inner` 从对应 smoltcp 套接字读取生效值。[选项入口](net/ax-net/src/udp.rs)

每个 smoltcp UDP 套接字独立维护 `rx_payload_limit`，默认接收容量为 65,536 字节，并保留 256 个元数据槽。调容与收包共用原有的套接字集合锁。扩容先分配并按队列顺序迁移载荷，分配失败时返回 `NoMemory`。缩容立即应用较小的入队上限，保留已经排队的载荷和元数据，队列读空后再尝试缩减实际分配。[入队与调容](third_party/smoltcp/src/socket/udp.rs)

依赖为 `smoltcp 0.13.1`，以 `MF-B/smoltcp` 的 `d02258d63bfc2a13da22d2bc3a6bc0d8de19ffb0` 为原始来源。源码随仓库保存在 `third_party/smoltcp`，通过 `Cargo.toml` 的本地路径补丁和 `Cargo.lock` 使宿主测试可复现。[固定来源](https://github.com/MF-B/smoltcp/commit/d02258d63bfc2a13da22d2bc3a6bc0d8de19ffb0)

## 1. Introduction

TGOSKits is an integrated repository for operating system and virtualization development. It brings together ArceOS, StarryOS, Axvisor, shared components, platform crates, and driver infrastructure in one workspace. A unified `cargo xtask` entry point is used for build, run, debug, and test workflows, making the repository suitable for component development, cross-system integration, and system-level validation.

Project site: [https://rcore-os.cn/tgoskits/](https://rcore-os.cn/tgoskits/). To understand the project scope and system relationships, start from the [TGOSKits documentation](https://rcore-os.cn/tgoskits/docs/introduction).

## 2. Repository

TGOSKits brings multiple standalone subprojects into the root repository through Git Subtree and provides unified entry points for building, running, testing, and documentation. The main directories are:

```text
tgoskits/
├── apps/                      # ArceOS and StarryOS application packages
├── benchmarks/                # benchmark suites and reports
├── bootloader/                # UEFI and platform bootloaders
├── components/                # reusable component crates
├── container/                 # CI and development container images
├── drivers/                   # reusable drivers and driver subsystems
├── fs/                        # filesystem crates
├── memory/                    # memory-management crates
├── net/                       # networking crates
├── os/
│   ├── arceos/                # ArceOS modular kernel
│   ├── StarryOS/              # StarryOS Linux-compatible OS
│   └── axvisor/               # Axvisor Type-I Hypervisor
├── platforms/                 # platform and board support crates
├── nixos-tests/               # NixOS integration tests
├── test-suit/                 # system-level test cases
├── tools/                     # repository and development tools
├── virtualization/            # virtualization support crates
├── xtask/                     # unified root command entry
├── scripts/                   # repository maintenance, test, and sync scripts
└── docs/                      # Docusaurus documentation site
```

For subtree synchronization, component layering, and development conventions, see [repository structure and collaboration](https://rcore-os.cn/tgoskits/docs/contributing/repo) and the [architecture overview](https://rcore-os.cn/tgoskits/docs/architecture/overview).

## 3. Quick Experience

### 3.1 Environment Setup

For a first run, the recommended path is to use the project container image. It already includes the Rust toolchain, QEMU, and common cross-compilation dependencies, matching the CI environment:

```bash
git clone https://github.com/rcore-os/tgoskits.git
cd tgoskits

docker pull ghcr.io/rcore-os/tgoskits-container:latest
docker run -it --rm \
  -v "$(pwd)":/workspace \
  -w /workspace \
  ghcr.io/rcore-os/tgoskits-container:latest
```

If you do not use the container, prepare at least Rust, basic build tools, and common QEMU packages. The recommended QEMU version is 11.1.1, matching the container and CI environment; distribution packages are usually enough for quick trials, but switch to the container if a target is missing or behavior differs:

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
sudo apt update
sudo apt install -y cmake make ninja-build pkg-config e2fsprogs fakeroot
sudo apt install -y qemu-system-arm qemu-system-riscv64 qemu-system-x86
cargo install cargo-binutils
```

See [quick start overview](https://rcore-os.cn/tgoskits/docs/quickstart/overview) and [CI and container images](https://rcore-os.cn/tgoskits/docs/build/ci) for the full environment guide.

### 3.2 QEMU Verification

First confirm that common QEMU commands are available, preferably matching QEMU 11.1.1 from the container and CI environment:

```bash
qemu-system-riscv64 --version
qemu-system-aarch64 --version
qemu-system-x86_64 --version
qemu-system-loongarch64 --version
```

Then use the unified `cargo xtask` entry point to run the three system paths:

```bash
# ArceOS: run the default Hello World
cargo xtask arceos qemu --arch aarch64

# StarryOS: prepare rootfs before the first run
cargo xtask starry rootfs --arch aarch64
cargo xtask starry qemu --arch aarch64

# Axvisor: run a Hypervisor QEMU scenario
cargo xtask axvisor qemu --arch aarch64
```

If you only want the shortest path to a successful run, start with the default ArceOS Hello World app. Pass `--package arceos-shell` when you specifically need the interactive Shell. For more systems, architecture combinations, and QEMU options, see the [quick start overview](https://rcore-os.cn/tgoskits/docs/quickstart/overview) and the [command reference](https://rcore-os.cn/tgoskits/docs/build/commands).

## 4. Contributing

Contributions through issues and pull requests should follow these rules:

1. Claim an issue in the approved quarterly plan and select its owner in `Assignees`.
2. Develop from `dev` and link each PR to one implementation issue. PRs without a linked issue will not be processed.
3. Include "current problem", "proposed changes", and "validation" in the PR body. The current problem may quote relevant issue content.
4. Run the checks needed for the change and record actual results and any unverified scope in the PR.

See the [contribution guide](./docs/community/contributing.md) for quarterly planning, issue decomposition, validation commands, and stable release requirements.

## 5. License

TGOSKits as a whole is licensed under [Apache-2.0](./LICENSE). Some subtree components may include their own license files; if there is any difference, use the license file in the component directory as the source of truth.
