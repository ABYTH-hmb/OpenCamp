#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

die() { printf '%s\n' "$*" >&2; exit 1; }
case "${1:-}" in
    ""|--check) ;;
    *) die '用法  bash install-card.sh [--check]' ;;
esac
sha256sum -c SHA256SUMS

root_dev=$(readlink -e /dev/disk/by-partuuid/efcbf9e7-03 || true)
boot_dev=$(readlink -e /dev/disk/by-partuuid/efcbf9e7-01 || true)
if [[ ! -b $root_dev || ! -b $boot_dev ]]; then
    lsblk -e 7 -o NAME,SIZE,FSTYPE,PARTUUID,MOUNTPOINTS
    die '未找到 ROCK 4D 原卡的 BOOT 和 ext4 分区。请在 VMware 中将 USB 读卡器连接到 101。'
fi
[[ $(lsblk -ndo PKNAME "$root_dev") == "$(lsblk -ndo PKNAME "$boot_dev")" ]] ||
    die 'BOOT 和 ext4 分区需要在同一张卡上。'
[[ $(lsblk -ndo FSTYPE "$boot_dev") == vfat && $(lsblk -ndo FSTYPE "$root_dev") == ext4 ]] ||
    die '原卡分区类型检查失败。'
vm_root=$(findmnt -nro MAJ:MIN /)
for dev in "$root_dev" "$boot_dev"; do
    [[ $(lsblk -ndo MAJ:MIN "$dev" | tr -d ' ') != "$vm_root" ]] ||
        die '目标分区是虚拟机系统盘。'
done
printf '识别到原卡  BOOT=%s，ext4=%s\n' "$boot_dev" "$root_dev"
[[ ${1:-} != --check ]] || exit 0
if [[ $EUID -ne 0 ]]; then exec sudo -- bash "$PWD/install-card.sh"; fi

scratch=$(mktemp -d /tmp/task2-card.XXXXXXXX)
boot_stage=
app_stage=
detach() {
    local rc=$?
    trap - EXIT
    if [[ -n $boot_stage ]]; then rm -f -- "$boot_stage"; fi
    if [[ -n $app_stage ]]; then rm -rf --one-file-system -- "$app_stage"; fi
    for location in "$scratch/boot" "$scratch/root"; do
        if mountpoint -q "$location"; then umount -- "$location" || rc=1; fi
    done
    rmdir -- "$scratch/boot" "$scratch/root" "$scratch" || rc=1
    exit "$rc"
}
mkdir "$scratch/boot" "$scratch/root"
trap detach EXIT

mount_card_part() {
    local device=$1 private_path=$2 result_var=$3 mount_dir
    mount_dir=$(findmnt -fnro TARGET --source "$device" | head -n 1 || true)
    if [[ -z $mount_dir ]]; then
        mount -o nosuid,nodev,noexec "$device" "$private_path"
        mount_dir=$private_path
    fi
    printf -v "$result_var" '%b' "$mount_dir"
}

mount_card_part "$root_dev" "$scratch/root" root
mount_card_part "$boot_dev" "$scratch/boot" boot
[[ -d $root/opt && ! -L $root/opt && -f $root/opt/ros2-loopback/run &&
   $(findmnt -nro MAJ:MIN -T "$root/opt") == "$(lsblk -ndo MAJ:MIN "$root_dev" | tr -d ' ')" ]] ||
    die 'ext4 分区缺少原卡的 /opt/ros2-loopback/run。'
[[ -s $boot/boot.scr && -s $boot/rock-4d.dtb && -s $boot/starryos.bin ]] ||
    die 'BOOT 分区缺少原有启动文件。'
strings "$boot/boot.scr" | grep -F 'fatload mmc 1:1 0x60200000 starryos.bin' >/dev/null ||
    die '当前 boot.scr 的内核文件或加载地址与原卡布局不符。'
strings "$boot/boot.scr" | grep -F 'root=PARTUUID=efcbf9e7-03' >/dev/null ||
    die '当前 boot.scr 指向了不同的根分区。'

dest="$root/opt/ros2-linger"
archive="$PWD/ros2-linger-arm64.tar.gz"
if [[ -e $dest || -L $dest ]]; then
    [[ -d $dest && ! -L $dest && -x $dest/run ]] ||
        die '原卡的 /opt/ros2-linger 路径不可用。'
    tar -dzf "$archive" -C "$root/opt" ||
        die '已有的 /opt/ros2-linger 与发布包不一致，请先检查该目录。'
    printf '复用卡上已经过文件比对的 /opt/ros2-linger\n'
else
    [[ $(df -Pk "$root/opt" | awk 'NR==2 {print $4}') -ge 153600 ]] ||
        die 'ext4 分区需要至少 150 MiB 可用空间。'
    app_stage=$(mktemp -d "$root/opt/.ros2-linger.XXXXXXXX")
    tar -xzf "$archive" -C "$app_stage" --no-same-owner
    tar -dzf "$archive" -C "$app_stage"
    [[ -x $app_stage/ros2-linger/run && -x $app_stage/ros2-linger/bin/tcp-probe ]] ||
        die '验收程序文件检查失败。'
fi

kernel="$PWD/rock-4d/starryos.bin"
if ! cmp -s -- "$kernel" "$boot/starryos.bin"; then
    boot_stage=$(mktemp "$boot/.starryos.bin.XXXXXXXX")
    cp -- "$kernel" "$boot_stage"
    cmp -- "$kernel" "$boot_stage"
    sync -f "$boot_stage"
fi
if [[ -n $app_stage ]]; then
    mv -nT -- "$app_stage/ros2-linger" "$dest"
    [[ ! -e $app_stage/ros2-linger ]] || die '安装目录已被占用，已停止。'
    rmdir -- "$app_stage"
    app_stage=
    sync -f "$dest"
fi
if [[ -n $boot_stage ]]; then
    mv -fT -- "$boot_stage" "$boot/starryos.bin"
    boot_stage=
    sync -f "$boot"
fi
cmp -- "$kernel" "$boot/starryos.bin"
sha256sum "$boot/starryos.bin"
printf '%s\n' '写入完成。请在 101 中安全弹出 SD 卡，插回板子，进入 Tabby 的系统 shell 后运行 cd /opt/ros2-linger && ./run'
