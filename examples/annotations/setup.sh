#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir .demo
cp repo/* .demo/
git init -q .demo
git -C .demo add .
git -C .demo -c user.name=Example -c user.email=example@example.invalid commit -qm baseline
