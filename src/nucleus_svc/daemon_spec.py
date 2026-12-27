"""The declarative grammar of the hidden ``nucleus svc daemon`` routes."""

from nucleus.core.cli import (
    CommandSpec,
    Option,
    Parsed,
    Positional,
    Subcommand,
    UsageError,
    render_usage,
)

"""Public API of this module."""
__all__ = ("DAEMON_SPEC", "DAEMON_SUBCOMMAND", "optional_value", "usage_error")

"""The help option shared by the daemon routes."""
_HELP = Option(
    long="--help",
    short="-h",
    dest="help",
    takes_value=False,
    help="Show help.",
)


def _pos(
    name: str,
    help_text: str,
    *,
    required: bool = True,
    variadic: bool = False,
) -> Positional:
    """Return one declared daemon positional argument."""
    return Positional(
        name=name,
        help=help_text,
        required=required,
        variadic=variadic,
    )


"""The daemon verbs and their nested arguments."""
_DAEMON = Subcommand(
    name="daemon",
    summary="Run a supervised daemon process.",
    handler="daemon",
    hidden=True,
    options=(_HELP,),
    subcommands=(
        Subcommand(
            name="caddy",
            summary="Run caddy with its state under the managed root.",
            handler="caddy",
            options=(_HELP,),
            positionals=(_pos("caddyfile", "Caddyfile path.", required=False),),
        ),
        Subcommand(
            name="camilladsp-heartbeat",
            summary="Run the CamillaDSP device binding heartbeat.",
            handler="camilladsp-heartbeat",
            options=(
                Option(
                    long="--port",
                    short=None,
                    dest="port",
                    takes_value=True,
                    help="CamillaDSP websocket port.",
                    metavar="PORT",
                    value_type="count",
                ),
                Option(
                    long="--config",
                    short=None,
                    dest="config",
                    takes_value=True,
                    help="CamillaDSP configuration file.",
                    metavar="PATH",
                    value_type="path",
                ),
                _HELP,
            ),
        ),
        Subcommand(
            name="camilladsp-run",
            summary="Run camilladsp under the service supervisor.",
            handler="camilladsp-run",
            options=(
                Option(
                    long="--port",
                    short=None,
                    dest="port",
                    takes_value=True,
                    help="CamillaDSP websocket port.",
                    metavar="PORT",
                    value_type="count",
                ),
                Option(
                    long="--statefile",
                    short=None,
                    dest="statefile",
                    takes_value=True,
                    help="CamillaDSP state file.",
                    metavar="PATH",
                    value_type="path",
                ),
                Option(
                    long="--logfile",
                    short=None,
                    dest="logfile",
                    takes_value=True,
                    help="CamillaDSP log file.",
                    metavar="PATH",
                    value_type="path",
                ),
                _HELP,
            ),
        ),
        Subcommand(
            name="jellyfin",
            summary="Run the Jellyfin media server.",
            handler="jellyfin",
            options=(_HELP,),
            positionals=(
                _pos("state-root", "Jellyfin state root.", required=False),
                _pos("log-dir", "Jellyfin log directory.", required=False),
                _pos("binary", "Jellyfin executable.", required=False),
            ),
        ),
        Subcommand(
            name="litellm-daemon",
            summary="Run the LiteLLM gateway with decrypted API key files.",
            handler="litellm-daemon",
            options=(_HELP,),
            positionals=(
                _pos("config", "LiteLLM configuration file.", required=False),
                _pos("poll-timeout", "Key-file poll ticks.", required=False),
                _pos(
                    "keyfile",
                    "KEYFILE:ENVVAR pairs to export.",
                    required=False,
                    variadic=True,
                ),
            ),
        ),
        Subcommand(
            name="rclone-mount",
            summary="Clean stale mount state or run an rclone mount.",
            handler="rclone-mount",
            options=(_HELP,),
            subcommands=(
                Subcommand(
                    name="clean",
                    summary="Clean one stale mount point.",
                    handler="rclone-mount",
                    options=(_HELP,),
                    positionals=(_pos("mount-point", "Mount point."),),
                ),
                Subcommand(
                    name="mount",
                    summary="Clean and run an rclone mount in the foreground.",
                    handler="rclone-mount",
                    options=(_HELP,),
                    positionals=(
                        _pos("instance", "Service instance id."),
                        _pos("log-file", "Mount log file."),
                        _pos("mount-point", "Mount point."),
                        _pos("remote-spec", "Rclone remote specification."),
                        _pos(
                            "rclone-flags",
                            "Forwarded rclone flags.",
                            required=False,
                            variadic=True,
                        ),
                    ),
                ),
            ),
        ),
        Subcommand(
            name="replica-sync",
            summary="Run one scheduled replica sync.",
            handler="replica-sync",
            options=(_HELP,),
        ),
        Subcommand(
            name="watchdog",
            summary="Run the service watchdog once or forever.",
            handler="watchdog",
            options=(
                Option(
                    long="--oneshot",
                    short=None,
                    dest="oneshot",
                    takes_value=True,
                    help="PowerShell-style boolean for a one-shot pass.",
                    metavar="BOOL",
                ),
                Option(
                    long="--scope",
                    short=None,
                    dest="scope",
                    takes_value=True,
                    help="Service scope to restrict the watchdog to.",
                    metavar="SCOPE",
                ),
                _HELP,
            ),
        ),
    ),
)

"""The daemon subtree used to render its own usage lines."""
DAEMON_SPEC = CommandSpec(
    name="svc",
    summary="List and control nucleus services.",
    description="List, inspect, and control nucleus service instances.",
    subcommands=(_DAEMON,),
)

"""The daemon subcommand embedded in the main ``nucleus svc`` spec."""
DAEMON_SUBCOMMAND = _DAEMON


def usage_error(parsed: Parsed, message: str) -> UsageError:
    """Build a usage error for ``parsed`` using the shared renderer."""
    return UsageError(message, render_usage(DAEMON_SPEC, command=parsed.command))


def optional_value(parsed: Parsed, dest: str) -> str:
    """Return an optional positional string or an empty string when absent."""
    raw = parsed.values.get(dest)
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    raise TypeError(f"positional '{dest}' is not a scalar string value")
