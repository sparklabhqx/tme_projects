#!/usr/bin/env bash
# Explicit boot opt-in for continuous local microphone captions, not LLM answers.
set -euo pipefail
cd -- "$(dirname -- "$0")"
unit=ventuno-captions.service
case "${1:-status}" in
  enable)
    # Linger is needed for boot without a desktop/SSH login; never change it silently.
    [[ "$(loginctl show-user "$(id -un)" -p Linger --value)" == yes ]] || {
      echo 'User linger is not enabled. Ask before changing login/boot policy.' >&2; exit 1;
    }
    [[ "$(systemctl is-enabled bluetooth.service 2>/dev/null || true)" == masked ]] || {
      echo 'Bluetooth must stay masked while the directly mounted panel is present.' >&2; exit 1;
    }
    mkdir -p "$HOME/.config/systemd/user"
    install -m 644 "$unit" "$HOME/.config/systemd/user/$unit"
    systemctl --user daemon-reload
    systemctl --user enable --now "$unit"
    echo 'Caption autostart enabled: microphone stays on until this service is stopped.'
    ;;
  disable)
    systemctl --user disable --now "$unit"
    echo 'Caption autostart disabled and microphone stopped.'
    ;;
  start|stop|restart)
    systemctl --user "$1" "$unit"
    ;;
  status)
    systemctl --user --no-pager --full status "$unit" || true
    ;;
  *)
    echo 'Usage: ./caption-autostart.sh enable|disable|start|stop|restart|status' >&2
    exit 2
    ;;
esac
