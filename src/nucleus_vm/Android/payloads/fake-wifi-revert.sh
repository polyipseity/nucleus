#!/system/bin/sh
# check-suppress:suppression_doc: best-effort cleanup; wlan0 may already be absent
ip link set wlan0 down 2>/dev/null || true
# check-suppress:suppression_doc: best-effort cleanup; wlan0 may already be absent
ip link delete wlan0 2>/dev/null || true
# check-suppress:suppression_doc: best-effort cleanup; wifi_eth may already be absent
ip link set wifi_eth down 2>/dev/null || true
# check-suppress:suppression_doc: best-effort cleanup; wifi_eth may already be renamed
ip link set wifi_eth name eth0 2>/dev/null || true
# check-suppress:suppression_doc: best-effort cleanup; eth0 may already be down
ip link set eth0 up 2>/dev/null || true
if [ -e /sys/module/virt_wifi ]; then
  # check-suppress:suppression_doc: best-effort cleanup; virt_wifi may already be unloaded or in use
  rmmod virt_wifi 2>/dev/null || true
fi
