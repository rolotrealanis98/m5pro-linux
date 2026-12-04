#!/bin/bash
# pause-cts.sh stop|cont : SIGSTOP/SIGCONT the vkcts2.sh runner (never deqp-vk); stop waits until no deqp-vk runs
p=$(pgrep -f 'vkcts2.sh mesa-aurora' | head -1); [ -n "$p" ] || { echo "no runner"; exit 0; }
case $1 in
  stop) kill -STOP $p; while pgrep -x deqp-vk >/dev/null; do sleep 2; done; echo "runner $p paused, no deqp-vk running";;
  cont) kill -CONT $p; echo "runner $p resumed";;
esac
