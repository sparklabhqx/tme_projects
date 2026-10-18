#!/usr/bin/env bash
# Offline build in the already-existing CPU builder. No host packages/devices.
set -euo pipefail
cd -- "$(dirname -- "$0")"
mkdir -p native
docker image inspect --format '{{.Id}}' ventuno-cpu-builder:local > native/BUILDER.txt
docker run --rm --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user "$(id -u):$(id -g)" \
  --tmpfs /tmp:rw,nosuid,nodev,size=64m \
  --mount "type=bind,src=$PWD,dst=/work,readonly" \
  --mount "type=bind,src=$PWD/native,dst=/work/native" -w /work \
  ventuno-cpu-builder:local bash -eu -c '
    cc -std=c11 -D_GNU_SOURCE -O3 -Wall -Wextra -Werror test_native_gpio.c -o native/test_native_gpio
    native/test_native_gpio
    cc -std=c11 -D_GNU_SOURCE -O3 -Wall -Wextra -Werror -fPIC -shared \
       -Wl,-z,relro,-z,now native_gpio.c -o native/libventuno_gpio.so.tmp
    mv native/libventuno_gpio.so.tmp native/libventuno_gpio.so
    { cc --version; sha256sum native_gpio.c test_native_gpio.c native/libventuno_gpio.so; } > native/BUILD.txt
  '
