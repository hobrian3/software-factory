#!/bin/sh
set -eu
cd "$(dirname "$0")"
target=$(mktemp -d)
cp -R repo/. "$target"
git init -q "$target"
git -C "$target" add .
git -C "$target" -c user.name=Example -c user.email=example@example.invalid commit -qm baseline
printf '%s\n' "$target"
