#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || { echo "Requires Apple Silicon macOS."; exit 1; }
command -v brew >/dev/null || { echo "Install Homebrew from https://brew.sh first."; exit 1; }
brew install lima python@3.12 skopeo
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
.venv/bin/python -m pip install -e .
echo "Run: source .venv/bin/activate"
echo "Then: cka doctor && cka provision"
