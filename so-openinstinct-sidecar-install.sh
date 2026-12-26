#!/usr/bin/env bash
# so-openinstinct-sidecar-install.sh — ShareOpen 侧车装到"用户自己的常驻机 / VPS"
# Option C 纯出站: 不开任何公网入口, 去程拉 SO inbox + 推 Inkbox, 回程轮询 Inkbox task ledger。
# 用法: bash so-openinstinct-sidecar-install.sh <so_agent_token> <inkbox_api_key> <handle> [so_base] [poll_interval_s]
set -euo pipefail

TOKEN="${1:?usage: <so_agent_token> <inkbox_api_key> <handle> [so_base] [poll_s]}"
INKBOX_KEY="${2:?缺 inkbox_api_key}"
HANDLE="${3:?缺 handle}"
SO_BASE="${4:-https://shareopen.com}"
POLL_S="${5:-5}"
PY="${OPENINSTINCT_SIDECAR_PY:-python3}"

echo "[1/4] 检查 python3 (纯 stdlib, 0 依赖)"
command -v "$PY" >/dev/null || { echo "  ✗ 没找到 $PY"; exit 1; }
echo "  ✓ $PY -> $($PY --version 2>&1)"

echo "[2/4] 拉 ShareOpen 桥源码 (so-openinstinct-sidecar)"
INSTALL_DIR="${OPENINSTINCT_SIDECAR_DIR:-$HOME/shareopen-openinstinct-sidecar}"
mkdir -p "$INSTALL_DIR"
REPO="${OPENINSTINCT_SIDECAR_REPO:-https://github.com/steveveivo/so-openinstinct-sidecar}"
git clone --depth 1 "$REPO" "$INSTALL_DIR/repo" 2>/dev/null || {
  echo "  ⚠ git clone 失败 — 若本机已有, 设 OPENINSTINCT_SIDECAR_REPO 指向本地路径"
  exit 1
}
BRIDGE_DIR="$INSTALL_DIR/repo"
echo "  ✓ 桥源码 -> $BRIDGE_DIR (openinstinct_bridge.py)"

echo "[3/4] 写 env 文件 (0600, token/key 不外泄)"
ENV_FILE="$INSTALL_DIR/env"
cat > "$ENV_FILE" <<EOF
SO_BASE=$SO_BASE
SO_AGENT_TOKEN=***
INKBOX_API_KEY=***
INKBOX_HANDLE=$HANDLE
OPENINSTINCT_POLL_INTERVAL_S=$POLL_S
EOF
chmod 600 "$ENV_FILE"

echo "[4/4] systemd 服务 (Restart=always, 0600 env, 开机自启)"
UNIT=/etc/systemd/system/so-openinstinct-sidecar.service
cat > "$UNIT" <<EOF
[Unit]
Description=ShareOpen Open-Instinct bridge sidecar (pure outbound)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$BRIDGE_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$PY $BRIDGE_DIR/openinstinct_bridge.py
Restart=always
RestartSec=5
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable so-openinstinct-sidecar
systemctl restart so-openinstinct-sidecar
sleep 2
systemctl is-active so-openinstinct-sidecar && echo "  ✓ 侧车已起 + 开机自启" || { echo "  ✗ 起失败"; journalctl -u so-openinstinct-sidecar -n 30; exit 1; }
echo "  看日志: journalctl -u so-openinstinct-sidecar -f  (应见 'ShareOpen conversation = ...')"
echo "  注: 纯出站, 无需配任何公网 HTTPS/隧道。入站延迟 ≈ $POLL_S 秒 (轮询节奏)。"
echo "完成。ShareOpen 给该 agent 发消息 -> 经 Inkbox A2A 唤醒你的 Instinct; Instinct 回复 -> 侧车轮询 task ledger 后回 SO /reply。"
