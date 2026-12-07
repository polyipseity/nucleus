#!/bin/sh
case "$*" in
"disconnect "*) exit 0 ;;
"connect "*) exit 0 ;;
"devices")
  printf "List of devices attached\nlocalhost:22040\tdevice\n"
  ;;
*"get-state"*) echo offline ;;
*"getprop sys.boot_completed"*) echo 1 ;;
*"getprop "*) echo userdebug ;;
*"id -u"*) echo 0 ;;
*) exit 0 ;;
esac
