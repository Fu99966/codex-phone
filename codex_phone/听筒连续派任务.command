#!/bin/zsh
set -eu
exec "${0:A:h}/听筒语音派任务.command" --repeat "$@"
