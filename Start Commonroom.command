#!/bin/zsh
cd "$(dirname "$0")"
APP="${HOME}/Applications/Commonroom.app"
if [[ -d "${APP}" ]]; then
  open "${APP}"
  exit 0
fi
echo "Commonroom is not installed yet. Installing first."
zsh scripts/install.sh
open "${APP}"
