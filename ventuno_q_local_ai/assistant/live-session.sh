#!/usr/bin/env bash
# Optional expiring SSH-independent transcription session. No LLM started/called.
set -euo pipefail
cd -- "$(dirname -- "$0")"
unit=ventuno-live.service
runtime=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
case "${1:-status}" in
  start)
    seconds=${2:-600}
    language=${3:-en}
    engine=${4:-words}
    case "$engine" in
      words)
        [[ "$language" == en ]] || { echo 'Word streaming is English-only. Use engine whisper for other languages.' >&2; exit 2; }
        command=words ;;
      whisper) command=live ;;
      *) echo 'Engine must be words or whisper.' >&2; exit 2 ;;
    esac
    [[ "$seconds" =~ ^[1-9][0-9]{0,2}$ ]] && (( seconds <= 600 )) || {
      echo 'Duration must be 1–600 seconds.' >&2; exit 1;
    }
    if systemctl --user is-active --quiet "$unit"; then
      echo 'Transcription session is already active.'; exit 0;
    fi
    umask 077
    # This user-manager version opens stdout before creating RuntimeDirectory.
    mkdir -p "$runtime/ventuno-live"
    chmod 700 "$runtime/ventuno-live"
    systemd-run --user --unit="$unit" --collect \
      --property=RuntimeDirectory=ventuno-live --property=RuntimeDirectoryMode=0700 \
      --property=UMask=0077 --property=NoNewPrivileges=yes \
      --property="StandardOutput=append:$runtime/ventuno-live/transcript.log" \
      --property="StandardError=append:$runtime/ventuno-live/status.log" \
      --property="RuntimeMaxSec=$((seconds + 60))" --property=TimeoutStopSec=55 \
      --property=KillMode=mixed \
      "$PWD/assistant" "$command" --seconds "$seconds" --language "$language" --display
    ;;
  stop)
    if systemctl --user is-active --quiet "$unit"; then
      systemctl --user stop "$unit"
    fi
    echo 'Transcription stopped.'
    ;;
  status)
    systemctl --user --no-pager status "$unit" || true
    ;;
  *) echo 'Usage: ./live-session.sh start [seconds=600] [language=en] [words|whisper] | stop | status' >&2; exit 2 ;;
esac
