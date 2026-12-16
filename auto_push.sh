#!/bin/bash
# 自动推送双远端（origin=GitHub，hf=HuggingFace Spaces）
# 2026-12 起改用 Steam++(Watt Toolkit) 的 GitHub 加速（hosts 模式，秒开），
# 不再启动 v2rayN。git 走直连（覆盖全局 proxy 配置，由 Steam++ hosts 接管解析）。
set -u
cd "$(dirname "$0")"

# 找到已安装的 Steam++（新版叫 Watt Toolkit）
APP=""
for a in "Watt Toolkit" "Steam++"; do
  open -Ra "$a" 2>/dev/null && APP="$a" && break
done

if [ -n "$APP" ]; then
  if pgrep -if "$APP" >/dev/null 2>&1; then
    echo "[auto_push] $APP 已在运行"
  else
    echo "[auto_push] 启动 $APP（GitHub/HF hosts 加速）..."
    open -a "$APP"
    sleep 4
  fi
else
  echo "[auto_push] 未检测到 Steam++/Watt Toolkit，尝试直连推送"
fi

GIT="git -c http.proxy= -c https.proxy= -c http.version=HTTP/1.1"

echo "[auto_push] 推送 origin (GitHub)..."
if $GIT push origin main 2>&1 | tail -2; then
  echo "[auto_push] origin OK"
else
  echo "[auto_push] origin 推送失败：请确认 Steam++ 已勾选「GitHub」加速并重启加速生效" >&2
  exit 1
fi

echo "[auto_push] 推送 hf (HuggingFace Spaces)..."
if $GIT push hf main 2>&1 | tail -2; then
  echo "[auto_push] hf OK"
else
  echo "[auto_push] hf 推送失败（SSH 走 22/443，Steam++ 若不含 HF 加速需单独处理）" >&2
  exit 1
fi

echo "[auto_push] 双远端推送完成"
