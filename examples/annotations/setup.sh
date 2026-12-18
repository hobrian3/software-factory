#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -e .demo ] || [ -L .demo ]; then
    if [ ! -L .demo ] && [ -d .demo/.git ] && [ ! -L .demo/.git ] &&
        [ -z "$(find .demo -type l -print -quit)" ] && diff -qr -x .git repo .demo >/dev/null; then
        echo "Reusing existing demo."
        exit 0
    fi
    echo "Existing .demo differs or is incomplete. Move it aside to preserve your work, then rerun setup." >&2
    exit 1
fi
mkdir .demo
cp repo/* .demo/
git init -q .demo
git -C .demo add .
git -C .demo -c user.name=Example -c user.email=example@example.invalid commit -qm baseline
