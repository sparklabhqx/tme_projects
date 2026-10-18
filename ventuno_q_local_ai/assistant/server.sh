#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
# Native CPU-only build; never download a model at runtime. No agent/tools enabled.
exec ./runtime/llama-server \
  --model ./models/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  --alias ventuno-local --host 127.0.0.1 --port 8081 \
  --ctx-size 4096 --parallel 1 --threads 4 --threads-batch 4 \
  --device none --gpu-layers 0 --offline --no-webui --no-slots \
  --no-agent --no-ui-mcp-proxy --cors-origins http://127.0.0.1:8081 --no-cors-credentials \
  --log-verbosity 2
