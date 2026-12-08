#!/bin/zsh
cd "$(dirname "$0")" || exit 1
mkdir -p bin
clang -fmodules -fmodules-cache-path="${TMPDIR:-/tmp}/switchdesk-clang" -I vendor/headers vendor/sources/i2c.m vendor/sources/ioregistry.m vendor/sources/m1ddc.m -framework CoreDisplay -o bin/m1ddc
