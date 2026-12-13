#!/usr/bin/env bash
# One-time setup of a Linux server for InfiniteBuild (Ubuntu 22.04/24.04, x86_64 or arm64).
# Installs Docker, adb, the binder kernel module redroid needs, and InfiniteBuild.
set -euo pipefail

echo "==> packages"
sudo apt-get update -y
sudo apt-get install -y docker.io adb git lzip python3-pip python3-venv openssl "linux-modules-extra-$(uname -r)" || \
  sudo apt-get install -y docker.io adb git lzip python3-pip python3-venv openssl
sudo usermod -aG docker "$USER" || true

echo "==> binder (Android IPC) for redroid containers"
sudo modprobe binder_linux devices="binder,hwbinder,vndbinder" || {
  echo "!! binder_linux module not available for this kernel. Use an Ubuntu generic/HWE kernel"
  echo "   (cloud 'minimal' kernels often lack it), or use --backend avd."; }
echo 'binder_linux' | sudo tee /etc/modules-load.d/redroid.conf >/dev/null
echo 'options binder_linux devices="binder,hwbinder,vndbinder"' | sudo tee /etc/modprobe.d/redroid.conf >/dev/null

echo "==> limits for 100+ instances"
sudo sysctl -w fs.inotify.max_user_instances=8192 fs.inotify.max_user_watches=1048576 vm.max_map_count=262144
printf 'fs.inotify.max_user_instances=8192\nfs.inotify.max_user_watches=1048576\nvm.max_map_count=262144\n' \
  | sudo tee /etc/sysctl.d/99-infinitebuild.conf >/dev/null

echo "==> memory savers: KSM (identical pages shared) + zram (compressed swap)"
echo 1 | sudo tee /sys/kernel/mm/ksm/run >/dev/null || true
echo 1000 | sudo tee /sys/kernel/mm/ksm/pages_to_scan >/dev/null || true
sudo apt-get install -y zram-tools && \
  printf 'ALGO=zstd\nPERCENT=50\n' | sudo tee /etc/default/zramswap >/dev/null && sudo systemctl restart zramswap || true
sudo sysctl -w vm.swappiness=100 >/dev/null   # prefer compressing idle memory over dropping cache
echo 'vm.swappiness=100' | sudo tee -a /etc/sysctl.d/99-infinitebuild.conf >/dev/null
printf '[Unit]\nDescription=KSM for InfiniteBuild\n[Service]\nType=oneshot\nExecStart=/bin/sh -c "echo 1 > /sys/kernel/mm/ksm/run; echo 1000 > /sys/kernel/mm/ksm/pages_to_scan"\n[Install]\nWantedBy=multi-user.target\n' \
  | sudo tee /etc/systemd/system/infinitebuild-ksm.service >/dev/null && sudo systemctl enable infinitebuild-ksm >/dev/null 2>&1 || true

echo "==> InfiniteBuild"
python3 -m venv ~/.infinitebuild-venv
~/.infinitebuild-venv/bin/pip install -q -e "$(dirname "$0")/.."
~/.infinitebuild-venv/bin/python -m playwright install --with-deps chromium
python3 -m venv ~/.infinitebuild-mitm && ~/.infinitebuild-mitm/bin/pip install -q mitmproxy   # API capture, own env

echo "==> pulling the Android image"
sudo docker pull "${INFINITEBUILD_REDROID_IMAGE:-redroid/redroid:14.0.0-latest}"

echo
echo "Done. Log out/in once (docker group), then:"
echo "  ~/.infinitebuild-venv/bin/infinitebuild up phone:10"
echo "  ~/.infinitebuild-venv/bin/infinitebuild status"
