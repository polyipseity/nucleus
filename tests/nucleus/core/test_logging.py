"""Behavioural tests for `nucleus.core.logging`."""

import io
from collections.abc import Iterator
from types import MappingProxyType

import pytest
import structlog

from nucleus.core import logging as nucleus_logging
from nucleus.core.output import Level, Palette, format_message

"""Public API of this test module (empty)."""
__all__ = ()

"""The escape byte every enabled style produces, spelled once."""
ESC = "\x1b"


@pytest.fixture(autouse=True)
def _restore_structlog() -> Iterator[None]:
    """Return structlog to its builtin defaults after each test."""
    yield
    structlog.reset_defaults()


def test_record_is_byte_identical_to_a_console_line() -> None:
    """A record renders through `format_message`, so the two lines cannot drift."""
    out = io.StringIO()
    plain = Palette(stdout_enabled=False, stderr_enabled=False)
    nucleus_logging.configure(command="apply", stream=out, palette=plain)
    nucleus_logging.get_logger("nucleus").info("built")
    assert out.getvalue() == format_message("apply", "built", paint=plain) + "\n"


def test_level_marker_matches_the_coloured_console_line() -> None:
    """A warning carries the same bold yellow marker the shell helper writes."""
    out = io.StringIO()
    nucleus_logging.configure(
        command="apply",
        stream=out,
        palette=Palette(stdout_enabled=True, stderr_enabled=True),
    )
    nucleus_logging.get_logger().warning("slow")
    assert out.getvalue() == (
        f"{ESC}[1mapply{ESC}[0m: {ESC}[1m{ESC}[33mwarning{ESC}[0m: slow\n"
    )


def test_notice_and_dry_run_carry_their_own_markers() -> None:
    """The two custom levels reach the same renderer as the stdlib names."""
    out = io.StringIO()
    nucleus_logging.configure(
        command="apply",
        stream=out,
        palette=Palette(stdout_enabled=True, stderr_enabled=True),
    )
    log = nucleus_logging.get_logger()
    log.notice("later")
    log.dry_run("would write")
    assert out.getvalue() == (
        f"{ESC}[1mapply{ESC}[0m: {ESC}[1m{ESC}[34m[notice]{ESC}[0m later\n"
        f"{ESC}[1mapply{ESC}[0m: {ESC}[1m{ESC}[35m[dry-run]{ESC}[0m would write\n"
    )


def test_records_below_the_configured_level_are_dropped() -> None:
    """The threshold keeps quieter records off the stream entirely."""
    out = io.StringIO()
    nucleus_logging.configure(
        command="apply",
        stream=out,
        palette=Palette(stdout_enabled=False, stderr_enabled=False),
        level="warning",
    )
    log = nucleus_logging.get_logger()
    log.info("quiet")
    log.debug("quieter")
    log.notice("still quiet")
    log.warning("kept")
    log.error("kept too")
    assert out.getvalue() == "apply: warning: kept\napply: error: kept too\n"


def test_unknown_level_names_name_the_level() -> None:
    """A typo in the threshold is a configuration error, not a silent fallback."""
    with pytest.raises(ValueError, match="unknown log level: loud"):
        nucleus_logging.configure(
            command="apply",
            stream=io.StringIO(),
            palette=Palette(stdout_enabled=False, stderr_enabled=False),
            level="loud",
        )


def test_configure_is_idempotent() -> None:
    """Calling it twice leaves one processor chain, so a record prints once."""
    out = io.StringIO()
    plain = Palette(stdout_enabled=False, stderr_enabled=False)
    for _ in range(2):
        nucleus_logging.configure(command="apply", stream=out, palette=plain)
    nucleus_logging.get_logger().info("once")
    assert out.getvalue() == "apply: once\n"


def test_logger_names_do_not_change_the_stream() -> None:
    """Every logger writes to the configured stream, since the F1 line names the command."""
    out = io.StringIO()
    nucleus_logging.configure(
        command="apply",
        stream=out,
        palette=Palette(stdout_enabled=False, stderr_enabled=False),
    )
    nucleus_logging.get_logger("nucleus", "apply").info("one")
    nucleus_logging.get_logger("other").info("two")
    assert out.getvalue() == "apply: one\napply: two\n"


def test_levels_pin_the_severity_order() -> None:
    """The table places the F1 names between `debug` and `error`."""
    assert nucleus_logging.LEVELS == MappingProxyType(
        {
            "critical": 50,
            "debug": 10,
            "dry_run": 25,
            "error": 40,
            "info": 20,
            "notice": 25,
            "warning": 30,
        }
    )


def test_every_f1_level_name_is_a_known_severity() -> None:
    """Each `Level` names a logged method, so no marker is unreachable."""
    for level in Level:
        assert level.value in nucleus_logging.LEVELS


def test_a_log_call_without_an_event_names_the_requirement() -> None:
    """A bare `info()` stays loud, but says which call needs an event string."""
    nucleus_logging.configure(
        command="apply",
        stream=io.StringIO(),
        palette=Palette(stdout_enabled=False, stderr_enabled=False),
    )
    with pytest.raises(
        ValueError,
        match=r"info\(\) on _StreamLogger has no event: a log call needs an event string",
    ):
        nucleus_logging.get_logger("nucleus").info()
