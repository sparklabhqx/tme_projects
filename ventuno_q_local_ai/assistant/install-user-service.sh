#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
if [[ "$PWD" != "$HOME/ventuno-assistant" ]]; then
    echo 'Deploy this project to ~/ventuno-assistant first.' >&2
    exit 1
fi
test -x runtime/llama-server
test -x runtime/whisper-cli
mkdir -p "$HOME/.config/systemd/user"
install -m 644 ventuno-llm.service "$HOME/.config/systemd/user/ventuno-llm.service"
systemctl --user daemon-reload
echo 'Installed user unit (not enabled, not started). Run ./assistant server start.'
