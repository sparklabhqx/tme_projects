#!/usr/bin/env bash
# Explicit networked preparation only. Never invoked by inference commands.
set -euo pipefail
cd -- "$(dirname -- "$0")"
ROOT=$PWD
mkdir -p models sources runtime logs
chmod 700 logs
python3 - <<'PY'
import hashlib, json, pathlib, subprocess
for m in json.load(open('models.json')).values():
    dest = pathlib.Path('models') / m['file']
    def valid(p):
        if not p.exists() or p.stat().st_size != m['size']:
            return False
        with p.open('rb') as f:
            return hashlib.file_digest(f, 'sha256').hexdigest() == m['sha256']
    if valid(dest):
        print(f'Verified {dest}', flush=True)
        continue
    if dest.exists():
        raise SystemExit(f'Refusing to overwrite invalid existing model: {dest}')
    part = dest.with_suffix(dest.suffix + '.part')
    url = f"https://huggingface.co/{m['repository']}/resolve/{m['revision']}/{m['file']}"
    subprocess.run(['curl', '--fail', '--location', '--retry', '3', '--continue-at', '-',
                    '--output', str(part), url], check=True)
    if not valid(part):
        raise SystemExit(f'Checksum/size mismatch: {part}; no model installed')
    part.rename(dest)
    print(f'Verified {dest}', flush=True)
PY
fetch_source() {
    local name=$1 commit=$2
    if [[ ! -d sources/$name/.git ]]; then
        git init "sources/$name"
        git -C "sources/$name" remote add origin "https://github.com/ggml-org/$name.git"
    fi
    git -C "sources/$name" fetch --depth 1 origin "$commit"
    git -C "sources/$name" checkout --detach "$commit"
    test "$(git -C "sources/$name" rev-parse HEAD)" = "$commit"
    test -z "$(git -C "sources/$name" status --porcelain --untracked-files=no)" || {
        echo "Refusing to build modified source tree: sources/$name" >&2
        exit 1
    }
}
fetch_source llama.cpp 7fe450e19305b828c199d602c23a8337aaa1f03b
fetch_source whisper.cpp 927cfce34f31707e17f2bff35c349632fb9e2c3a
# Toolchain installed ONLY inside a build container, never into the host OS.
# Clean Ubuntu 24.04 image, pinned by digest (existing vendor image has broken apt dependencies).
docker build --pull=false -t ventuno-cpu-builder:local -f Dockerfile.build .
docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges \
    --user "$(id -u):$(id -g)" -e LD_LIBRARY_PATH= -e ADSP_LIBRARY_PATH= \
    --mount "type=bind,src=$ROOT,dst=$ROOT" -w "$ROOT" \
    --entrypoint /bin/bash ventuno-cpu-builder:local -euxc '
    cmake -S sources/llama.cpp -B sources/llama.cpp/build -G Ninja \
      -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DGGML_OPENMP=OFF -DGGML_CUDA=OFF -DGGML_VULKAN=OFF \
      -DGGML_HEXAGON=OFF -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF
    cmake --build sources/llama.cpp/build --target llama-server -j 4
    cp sources/llama.cpp/build/bin/llama-server runtime/
    cmake -S sources/whisper.cpp -B sources/whisper.cpp/build -G Ninja \
      -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DGGML_OPENMP=OFF -DGGML_CUDA=OFF -DGGML_VULKAN=OFF \
      -DWHISPER_BUILD_TESTS=OFF
    cmake --build sources/whisper.cpp/build --target whisper-cli -j 4
    cp sources/whisper.cpp/build/bin/whisper-cli runtime/
    '
runtime/llama-server --version
runtime/whisper-cli --help > logs/whisper-help.txt 2>&1
sha256sum runtime/llama-server runtime/whisper-cli > runtime/SHA256SUMS
printf '\nPreparation complete. No inference server or microphone started.\n'
