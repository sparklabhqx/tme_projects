# VENTUNO Q local LLM + speech baseline

Research date: **2026-09-24**. This was public, read-only research only: no board access, credentials, installs, or model downloads were used.

## Recommendation in one minute

1. Establish a known-good **CPU-only** baseline first with pinned upstream releases:
   - `llama.cpp` **v0.5.0** and official Qwen **Qwen2.5-1.5B-Instruct Q4_K_M**.
   - `whisper.cpp` **v1.9.4** and multilingual Whisper **base** (`ggml-base.bin`, not `base.en`).
2. Start the LLM with a 4K context, one server slot, and six threads; benchmark 4/6/8 threads rather than assuming all heterogeneous ARM cores help.
3. Bind `llama-server` explicitly to `127.0.0.1`. Use an SSH tunnel if another machine needs it; do not change it to `0.0.0.0` merely for convenience.
4. Treat the exact Qwen `Q4_K_M` file as a **CPU/GPU model, not an NPU model**. Qualcomm's own GenieX documentation says K-quants such as `Q4_K_M` are not optimized for Hexagon and normally run on GPU/CPU.
5. For a later, genuine NPU trial, use either a `Q4_0` GGUF with the experimental llama.cpp Hexagon backend/GenieX, or a chipset-specific Qualcomm AI Engine Direct bundle. Qualcomm AI Hub has VENTUNO Q assets for **Qwen3-1.7B W4A16** and **Whisper-Base**; these are different artifacts and runtimes from the CPU baseline.

The 16 GB RAM and 39 GB free space are ample for these baseline files (about 1.04 GiB and 141 MiB respectively), their source trees, and builds. A 4K context avoids unnecessary latency and memory use while validating the setup.

## Pinned sources

| Component | Official pin | Resolved commit | Official source |
|---|---:|---|---|
| llama.cpp | `v0.5.0` | `7fe450e19305b828c199d602c23a8337aaa1f03b` | [release](https://github.com/ggml-org/llama.cpp/releases/tag/v0.5.0), [commit](https://github.com/ggml-org/llama.cpp/commit/7fe450e19305b828c199d602c23a8337aaa1f03b) |
| whisper.cpp | `v1.9.4` | `927cfce34f31707e17f2bff35c349632fb9e2c3a` | [release](https://github.com/ggml-org/whisper.cpp/releases/tag/v1.9.4), [commit](https://github.com/ggml-org/whisper.cpp/commit/927cfce34f31707e17f2bff35c349632fb9e2c3a) |

These were the latest non-prerelease GitHub releases on the research date. Both are annotated tags; the table records the commit obtained after dereferencing the tag. Pin the full commit and verify `git rev-parse HEAD`, rather than building a moving `master` branch.

Suggested native ARM64 CPU builds on Ubuntu 24.04 (commands for later use; not run during this research):

```bash
# Typical prerequisites
sudo apt update
sudo apt install -y build-essential cmake git curl ca-certificates ffmpeg

# llama.cpp
git clone --branch v0.5.0 --depth 1 https://github.com/ggml-org/llama.cpp.git
cd llama.cpp
test "$(git rev-parse HEAD)" = 7fe450e19305b828c199d602c23a8337aaa1f03b
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=ON
cmake --build build --config Release -j "$(nproc)" \
  --target llama-cli llama-server llama-bench
cd ..

# whisper.cpp
git clone --branch v1.9.4 --depth 1 https://github.com/ggml-org/whisper.cpp.git
cd whisper.cpp
test "$(git rev-parse HEAD)" = 927cfce34f31707e17f2bff35c349632fb9e2c3a
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=ON
cmake --build build --config Release -j "$(nproc)" --target whisper-cli
```

This deliberately uses the default CPU/ARM NEON path. OpenBLAS can improve some large-batch prompt processing but not ordinary token generation; omit it until there is a measured baseline. Official build references: [llama.cpp build guide at v0.5.0](https://github.com/ggml-org/llama.cpp/blob/v0.5.0/docs/build.md) and [whisper.cpp README at v1.9.4](https://github.com/ggml-org/whisper.cpp/blob/v1.9.4/README.md).

## Pinned model downloads and hashes

### Qwen2.5-1.5B-Instruct Q4_K_M

- Publisher: the official [`Qwen`](https://huggingface.co/Qwen) organization.
- Repository revision: `91cad51170dc346986eccefdc2dd33a9da36ead9`.
- File: `qwen2.5-1.5b-instruct-q4_k_m.gguf`.
- Size: **1,117,320,736 bytes** (about 1.04 GiB).
- SHA-256: **`6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`**.
- [Official model card](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9) · [pinned file page](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/blob/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf)

```bash
mkdir -p models
curl --fail --location --retry 3 --continue-at - \
  --output models/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  'https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/91cad51170dc346986eccefdc2dd33a9da36ead9/qwen2.5-1.5b-instruct-q4_k_m.gguf'

printf '%s  %s\n' \
  '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e' \
  'models/qwen2.5-1.5b-instruct-q4_k_m.gguf' | sha256sum -c -
```

The official card describes 1.54B parameters, 32,768-token native context, and multilingual support. Loading that full context is unnecessary for a first embedded baseline; explicitly request 4,096.

### Multilingual Whisper base

- Publisher: [`ggerganov/whisper.cpp`](https://huggingface.co/ggerganov/whisper.cpp), the model repository used by whisper.cpp's official downloader.
- Repository revision: `5359861c739e955e79d9a303bcbc70fb988958b1`.
- File: **`ggml-base.bin`** (multilingual). Do **not** substitute `ggml-base.en.bin`.
- Size: **147,951,465 bytes** (about 141.1 MiB).
- SHA-256: **`60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe`**.
- [Pinned repository](https://huggingface.co/ggerganov/whisper.cpp/tree/5359861c739e955e79d9a303bcbc70fb988958b1) · [pinned file page](https://huggingface.co/ggerganov/whisper.cpp/blob/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin) · [official model documentation](https://github.com/ggml-org/whisper.cpp/blob/v1.9.4/models/README.md)

```bash
mkdir -p models
curl --fail --location --retry 3 --continue-at - \
  --output models/ggml-base.bin \
  'https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin'

printf '%s  %s\n' \
  '60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe' \
  'models/ggml-base.bin' | sha256sum -c -
```

### Where the hashes came from

For each pinned Hugging Face URL, the initial (pre-redirect) response supplies `x-repo-commit`, `x-linked-size`, and `x-linked-etag`. For these LFS objects, `x-linked-etag` is the SHA-256 object ID. The same values appear in Hugging Face's expanded repository-tree metadata:

- [Qwen expanded metadata](https://huggingface.co/api/models/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9?recursive=true&expand=true)
- [Whisper expanded metadata](https://huggingface.co/api/models/ggerganov/whisper.cpp/tree/5359861c739e955e79d9a303bcbc70fb988958b1?recursive=true&expand=true)

To audit the server metadata without downloading the payload:

```bash
curl -sSI 'PINNED_RESOLVE_URL' | \
  grep -Ei '^(x-repo-commit|x-linked-size|x-linked-etag):'
```

Do not mistake the final Xet CDN `ETag` for the file SHA-256. The conclusive local check is still `sha256sum -c` after download.

## llama-server: safe loopback baseline

From the `llama.cpp` source directory, assuming the model directory is alongside it:

```bash
./build/bin/llama-server \
  --model ../models/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  --alias qwen2.5-1.5b-instruct \
  --host 127.0.0.1 \
  --port 8080 \
  --ctx-size 4096 \
  --parallel 1 \
  --threads 6 \
  --threads-batch 6 \
  --device none \
  --jinja
```

Relevant pinned options from the [v0.5.0 server documentation](https://github.com/ggml-org/llama.cpp/blob/v0.5.0/tools/server/README.md):

- `--host 127.0.0.1`: loopback only (also the current default, but make it explicit).
- `--port 8080`: HTTP port.
- `--ctx-size 4096`: a practical initial context instead of loading the model's 32K context.
- `--parallel 1`: one slot, avoiding per-slot context surprises on a baseline.
- `--threads` / `--threads-batch`: generation and prompt-processing CPU threads.
- `--device none`: force CPU-only even if another backend is compiled later.
- `--jinja`: use the GGUF's embedded chat template; enabled by default in this release.
- `--alias`: stable API model ID.

Six threads is a starting point because the upstream Snapdragon runner currently defaults to six, not a guaranteed optimum. Compare 4, 6, and 8 on the same prompt/audio while observing thermals and sustained throughput.

Health and OpenAI-compatible chat API checks:

```bash
curl -fsS http://127.0.0.1:8080/health
curl -fsS http://127.0.0.1:8080/v1/models

curl -fsS http://127.0.0.1:8080/v1/chat/completions \
  -H 'Content-Type: application/json' \
  --data-binary @- <<'JSON'
{
  "model": "qwen2.5-1.5b-instruct",
  "messages": [
    {"role": "system", "content": "You are a concise local assistant."},
    {"role": "user", "content": "Reply with one short sentence confirming the service works."}
  ],
  "temperature": 0.2,
  "max_tokens": 64,
  "stream": false
}
JSON
```

No API key is needed for a strictly loopback-only service. For access from a workstation, keep the server on loopback and forward it:

```bash
ssh -L 8080:127.0.0.1:8080 USER@BOARD
```

## whisper-cli baseline

Although current CLI help lists several input formats, the project README still recommends 16-bit WAV for reliable CLI use. Normalize arbitrary input first:

```bash
ffmpeg -i input.mp3 -ar 16000 -ac 1 -c:a pcm_s16le input-16k-mono.wav
```

Then run CPU-only multilingual transcription:

```bash
./build/bin/whisper-cli \
  --model ../models/ggml-base.bin \
  --file ../input-16k-mono.wav \
  --language auto \
  --threads 6 \
  --no-gpu \
  --output-txt \
  --output-json \
  --output-file ../transcript
```

This creates `transcript.txt` and `transcript.json`. Practical options from the pinned [whisper-cli documentation](https://github.com/ggml-org/whisper.cpp/blob/v1.9.4/examples/cli/README.md):

- `-l auto` / `--language auto`: detect the spoken language. If known, supply its language code for more predictable results.
- `-tr` / `--translate`: translate speech to English; omit it to transcribe in the source language.
- `-otxt`, `-oj`, `-osrt`, `-ovtt`: text, JSON, SRT, or WebVTT output.
- `-of NAME`: output basename without an extension.
- `-t N`: computation threads.
- `-ng`: disable any compiled GPU backend.

## Genuine Qualcomm acceleration paths

### Important platform-name mapping

Qualcomm's current GenieX platform table identifies **Dragonwing IQ-8275** with SoC ID **`QCS8275`** and AI Hub chipset ID **`qualcomm-qcs8275`**. It does not list `QCS8300` as that asset ID. Confirm what the board/BSP reports before selecting a chipset-specific bundle; for current VENTUNO Q catalog assets, the official mapping is `qualcomm-qcs8275`.

Source: [GenieX supported platforms](https://geniex.aihub.qualcomm.com/en/get-started/platforms).

### 1. Upstream llama.cpp Hexagon backend

This is now a real upstream option in llama.cpp v0.5.0, but it is explicitly marked **experimental**. Its Snapdragon documentation supports Linux ARM64 builds using the official `ghcr.io/snapdragon-toolchain/arm64-linux:v0.7` toolchain, and describes CPU, Adreno OpenCL, and Hexagon NPU backends. A direct NPU run uses a device such as `HTP0` plus `-ngl 99`.

- [Pinned Snapdragon backend guide](https://github.com/ggml-org/llama.cpp/blob/v0.5.0/docs/backend/snapdragon/README.md)
- [Pinned Snapdragon Linux guide](https://github.com/ggml-org/llama.cpp/blob/v0.5.0/docs/backend/snapdragon/linux.md)

The documented, tested weight format is `Q4_0`. This does **not** establish that the selected `Q4_K_M` baseline is NPU accelerated. Runtime proof should include `--list-devices` showing Hexagon and logs showing tensors/model buffers on `HTP0`; merely loading a GGUF on a Qualcomm SoC proves nothing about NPU use.

### 2. Qualcomm GenieX / Qualcomm AI Engine Direct

Qualcomm's open-source **GenieX** is a developer-preview runtime validated for Linux ARM64 on QCS8275/IQ-8275. The latest stable release found was **v0.7.0**, commit `c86fe489b69847a7945f3d02eacb393d02913018`: [release](https://github.com/qualcomm/GenieX/releases/tag/v0.7.0), [source](https://github.com/qualcomm/GenieX).

It has two materially different paths:

- `llama_cpp`: GGUF on CPU, Adreno GPU, or Hexagon HTP. Qualcomm recommends **Q4_0** for NPU. Its precision table explicitly classifies `Q4_K_M`, `Q5_K_M`, and other K-quants as **GPU/CPU, not optimized for Hexagon**.
- `qairt` (Qualcomm AI Engine Direct): chipset-specific, precompiled NPU-only bundles, commonly W4A16. Precision, context, and KV cache are baked into the bundle.

Official references: [runtime comparison](https://geniex.aihub.qualcomm.com/en/get-started/platforms.md), [precision support](https://geniex.aihub.qualcomm.com/en/models/supported.md), and [Linux ARM64 requirements](https://geniex.aihub.qualcomm.com/en/run/cli/install.md). NPU use requires the Qualcomm BSP/driver libraries (including FastRPC/QNN); a generic Ubuntu userspace alone is insufficient.

A close small-LLM NPU alternative—not the same model—is [Qualcomm AI Hub Qwen3-1.7B](https://aihub.qualcomm.com/models/qwen3_1_7b). Its official page lists Arduino VENTUNO Q / `qualcomm-qcs8275`, Q4_0 `geniex_llamacpp` assets, and W4A16 `geniex_qairt` assets. Prefer the chipset-specific W4A16 QAIRT bundle for peak NPU use, or Q4_0 for the broader llama.cpp path. No current official VENTUNO Q QAIRT entry for the exact Qwen2.5-1.5B Q4_K_M baseline was found.

### 3. Qualcomm Whisper-Base NPU asset

[Qualcomm AI Hub Whisper-Base](https://aihub.qualcomm.com/models/whisper_base) is a genuine multilingual NPU alternative. The current official page explicitly lists:

- Arduino VENTUNO Q and chipset `qualcomm-qcs8275`;
- chipset-specific `precompiled_qnn_onnx`, `qnn_context_binary`, and Voice AI assets;
- encoder/decoder profiling with NPU as the primary compute unit and all reported layers on NPU.

It is **not** `ggml-base.bin`, is not consumed by `whisper-cli`, and uses Qualcomm QNN/Voice AI deployment APIs. Upstream whisper.cpp v1.9.4 does not document a Qualcomm Hexagon/QNN backend. Therefore use `whisper-cli + ggml-base.bin` for the simple CPU baseline, then evaluate the AI Hub artifact as a separate integration if NPU performance justifies the added runtime/BSP dependency.

## Suggested acceptance checks

1. Both Git checkouts match the full commits above.
2. Both model files pass `sha256sum -c` and exact byte-size checks.
3. `llama-server` listens only on `127.0.0.1:8080`; `/health`, `/v1/models`, and one chat request succeed.
4. Qwen output is coherent through the embedded chat template at 4K context.
5. Whisper correctly detects at least two expected languages using the same short, clean 16 kHz test clips.
6. Record sustained, not first-run-only, results for 4/6/8 CPU threads and monitor throttling.
7. For any later NPU claim, save backend logs proving `HTP0`/QNN execution. Do not infer NPU use from the `.gguf` extension, the Qualcomm chipset, or a command that merely completes successfully.
