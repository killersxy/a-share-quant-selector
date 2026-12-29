#!/bin/bash
# ============================================================
# 每日看板 → GitHub 公开仓库同步
# 用法：./sync_github.sh
# 说明：把 output/daily_report.html 覆盖到 index.html（GitHub Pages 入口），
#       连同 output/ 下的评估与统计一并提交；无变化自动跳过，不产生空提交。
#       仓库：https://github.com/killersxy/a-share-quant-selector （public）
# ============================================================
set -e
cd "$(dirname "$0")"

REPO_DIR="$(pwd)"
REMOTE="https://github.com/killersxy/a-share-quant-selector.git"

# 确保 git 用 gh 的凭据（无人值守环境）
if command -v gh >/dev/null 2>&1; then
  gh auth setup-git >/dev/null 2>&1 || true
fi

# 首次初始化（幂等）
if [ ! -d "$REPO_DIR/.git" ]; then
  git init -q -b main
  git config user.name "killersxy"
  git config user.email "killersxy@users.noreply.github.com"
  git remote add origin "$REMOTE" 2>/dev/null || git remote set-url origin "$REMOTE"
fi

[ -f "$REPO_DIR/output/daily_report.html" ] || { echo "⚠️ 未找到 output/daily_report.html，跳过同步"; exit 0; }

cp "$REPO_DIR/output/daily_report.html" "$REPO_DIR/index.html"

git add index.html output/ README.md 2>/dev/null || true

if git diff --cached --quiet; then
  echo "ℹ️ 看板无变化，跳过同步"
  exit 0
fi

TODAY="$(date +%F)"
git commit -q -m "sync: 每日看板更新 $TODAY"
git push -q origin main

echo "✅ 看板已同步到 GitHub（public）：https://github.com/killersxy/a-share-quant-selector"
