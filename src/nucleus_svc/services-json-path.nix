# Single store path for src/nucleus_svc/services.json: used by watchdog daemons
# that cannot read repo-relative paths at runtime (launchd/systemd sandbox).
_:
builtins.path {
  path = ./services.json;
  name = "nucleus-services-json";
}
