#!/system/bin/sh
if ip link show wlan0 2>/dev/null | grep -q wlan0; then
  # check-suppress:suppression_doc: best-effort link enable; wlan0 may be absent or restricted
  ip link set wlan0 up 2>/dev/null || true
  # check-suppress:suppression_doc: best-effort Wi-Fi enable; the service may be unavailable
  svc wifi enable 2>/dev/null || true
  # check-suppress:suppression_doc: best-effort Wi-Fi enable; cmd may not support the subcommand
  cmd wifi set-wifi-enabled enabled 2>/dev/null || true
  sleep 1
  # check-suppress:suppression_doc: best-effort VirtWifi join; the VM has no real Wi-Fi adapter
  cmd wifi connect-network VirtWifi open 2>/dev/null || cmd -w wifi connect-network VirtWifi open 2>/dev/null || true
  sleep 2
  exit 0
fi
loaded=0
for dir in /vendor/lib/modules /odm/lib/modules /vendor_dlkm/lib/modules; do
  if [ -d "$dir" ] && modprobe -d "$dir" virt_wifi 2>/dev/null; then
    loaded=1
    break
  fi
done
if [ "$loaded" -eq 0 ]; then
  # check-suppress:suppression_doc: best-effort module load; virt_wifi may already be loaded or unavailable
  modprobe virt_wifi 2>/dev/null || true
fi
if [ ! -e /sys/module/virt_wifi ]; then
  echo "virt_wifi: module not loaded (checked /vendor/lib/modules, /odm/lib/modules, /vendor_dlkm/lib/modules)" >&2
  exit 1
fi
eth=""
for iface in eth0 eth1; do
  if ip link show "$iface" 2>/dev/null | grep -q "$iface"; then
    eth="$iface"
    break
  fi
done
if [ -z "$eth" ]; then
  # WHY: the eth fallback strips the kernel peer suffix (eth0@ifN or eth0:...)
  #   from ip -o link show so awk's $2 stays a usable interface name.
  eth="$(ip -o link show 2>/dev/null | awk -F': ' '/: eth/{sub(/[:@].*/, "", $2); print $2; exit}')"
fi
if [ -z "$eth" ]; then
  echo "virt_wifi: no ethernet interface found" >&2
  exit 1
fi
ip link set "$eth" down &&
  ip link set "$eth" name wifi_eth &&
  ip link set wifi_eth up &&
  ip link add link wifi_eth name wlan0 type virt_wifi &&
  ip link set wlan0 up || exit 1
# check-suppress:suppression_doc: best-effort Wi-Fi enable; the service may be unavailable
svc wifi enable 2>/dev/null || true
# check-suppress:suppression_doc: best-effort Wi-Fi enable; cmd may not support the subcommand
cmd wifi set-wifi-enabled enabled 2>/dev/null || true
sleep 1
# check-suppress:suppression_doc: best-effort VirtWifi join; the VM has no real Wi-Fi adapter
cmd wifi connect-network VirtWifi open 2>/dev/null || cmd -w wifi connect-network VirtWifi open 2>/dev/null || true
sleep 2
