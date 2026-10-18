#!/bin/bash
# Double-click in Finder, or run from a real Terminal. No model/audio on the Mac.
# Override only the SSH destination if needed: VENTUNO_HOST=ventunoq-ip ./ventuno-ai.command
set -euo pipefail
exec /usr/bin/ssh -t -o BatchMode=yes -o ConnectTimeout=10 \
  -- "${VENTUNO_HOST:-ventunoq}" \
  'cd ~/ventuno-assistant && exec python3 terminal_chat.py --start-server --clear-screen'
