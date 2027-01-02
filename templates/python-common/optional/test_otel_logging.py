"""Unit tests for ``configure_otel_logging`` (blueprintx#438).

Layout-agnostic import shim — the same file serves the chassis (DDD) and utils (MVC)
placements, mirroring ``tests/unit/test_typing.py``.
"""

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
import logging
import threading

import pytest


try:
    from utils.otel_logging import (
        _build_otel_handler,
        _is_cleartext_with_credentials,
        _signal_override,
        configure_otel_logging,
    )
except ModuleNotFoundError:
    from chassis.otel_logging import (
        _build_otel_handler,
        _is_cleartext_with_credentials,
        _signal_override,
        configure_otel_logging,
    )


def test_signal_override_ignores_a_set_but_empty_signal_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty signal variable defers to the generic one, as the exporter does."""
    monkeypatch.setenv("BX_TEST_SIGNAL", "")
    monkeypatch.setenv("BX_TEST_GENERIC", "http://generic.example:4318")

    assert (
        _signal_override("BX_TEST_SIGNAL", str_generic_var="BX_TEST_GENERIC")
        == "http://generic.example:4318"
    )


def test_signal_override_falls_back_when_the_signal_variable_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An absent signal variable defers to the generic one."""
    monkeypatch.delenv("BX_TEST_SIGNAL", raising=False)
    monkeypatch.setenv("BX_TEST_GENERIC", "http://generic.example:4318")

    assert (
        _signal_override("BX_TEST_SIGNAL", str_generic_var="BX_TEST_GENERIC")
        == "http://generic.example:4318"
    )


class _RedirectingHandler(BaseHTTPRequestHandler):
    """Record each POST path on the server and answer with a redirect."""

    def do_POST(self) -> None:  # noqa: N802
        """Consume the body, then send the caller elsewhere."""
        self.server.list_paths.append(self.path)
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(307)
        self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def list_redirected_paths(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Export one record to a loopback collector that answers with a redirect.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Pytest-provided environment patcher.

    Yields
    ------
    list[str]
        The request paths the server received.
    """
    cls_server = HTTPServer(("127.0.0.1", 0), _RedirectingHandler)
    cls_server.list_paths = []
    threading.Thread(target=cls_server.serve_forever, daemon=True).start()
    try:
        monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", raising=False)
        monkeypatch.setenv(
            "OTEL_EXPORTER_OTLP_ENDPOINT", f"http://127.0.0.1:{cls_server.server_port}"
        )
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        cls_handler = _build_otel_handler()
        cls_handler.handle(logging.makeLogRecord({"msg": "probe", "levelno": logging.ERROR}))
        cls_handler._logger_provider.shutdown()
        yield cls_server.list_paths
    finally:
        cls_server.shutdown()
        cls_server.server_close()


@pytest.mark.allow_network
def test_exporter_never_follows_a_redirect(list_redirected_paths: list[str]) -> None:
    """A 3xx must not carry the credential headers to the redirect target (CWE-319)."""
    assert list_redirected_paths == ["/v1/logs"]


def test_building_the_handler_leaves_global_logging_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The handler is attached only where asked: no root handler, no patched logging call."""
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    cls_root = logging.getLogger()
    tuple_before = (logging.basicConfig, logging.getLogRecordFactory(), list(cls_root.handlers))

    cls_handler = _build_otel_handler()
    tuple_after = (logging.basicConfig, logging.getLogRecordFactory(), list(cls_root.handlers))
    cls_handler._logger_provider.shutdown()

    assert tuple_after == tuple_before


def test_configure_otel_logging_no_endpoint_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """No OTEL_EXPORTER_OTLP_ENDPOINT -> no handler is added, no OTel import is attempted.

    This is the witness-the-negative-direction case blueprintx#438 asks for: a project
    that never opted into a collector must run — and stay silent over the network — exactly
    as it did before this seam existed.
    """
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", raising=False)
    cls_logger = logging.getLogger("test_otel_logging_no_endpoint")
    cls_logger.handlers.clear()

    configure_otel_logging(cls_logger)

    assert cls_logger.handlers == []


@pytest.fixture
def tuple_endpoint_logger(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[logging.Logger, logging.Handler]]:
    """Configure a logger that already has a local handler, with an endpoint set.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Pytest-provided environment patcher.

    Yields
    ------
    tuple[logging.Logger, logging.Handler]
        The configured logger and the handler it carried before OTel was attached.
    """
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    cls_logger = logging.getLogger("test_otel_logging_with_endpoint")
    cls_logger.handlers.clear()
    cls_existing_handler = logging.NullHandler()
    cls_logger.addHandler(cls_existing_handler)
    configure_otel_logging(cls_logger)
    yield cls_logger, cls_existing_handler
    cls_logger.handlers.clear()


def test_configure_otel_logging_with_endpoint_keeps_the_existing_handler(
    tuple_endpoint_logger: tuple[logging.Logger, logging.Handler],
) -> None:
    """An endpoint configured -> the project's existing local handler is untouched."""
    cls_logger, cls_existing_handler = tuple_endpoint_logger
    assert cls_existing_handler in cls_logger.handlers


def test_configure_otel_logging_with_endpoint_adds_exactly_one_handler(
    tuple_endpoint_logger: tuple[logging.Logger, logging.Handler],
) -> None:
    """An endpoint configured -> the OTLP handler is attached beside the existing one."""
    cls_logger, _ = tuple_endpoint_logger
    int_existing_and_otlp_handlers = 2
    assert len(cls_logger.handlers) == int_existing_and_otlp_handlers


def _configure_cleartext_with_headers(
    monkeypatch: pytest.MonkeyPatch, *, caplog: pytest.LogCaptureFixture
) -> logging.Logger:
    """Configure a logger against an off-host http:// endpoint that carries credentials.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Pytest-provided environment patcher.
    caplog : pytest.LogCaptureFixture
        Pytest-provided log capture.

    Returns
    -------
    logging.Logger
        The logger after ``configure_otel_logging`` ran.
    """
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_HEADERS", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.example.com:4318")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=Bearer secret-token")
    cls_logger = logging.getLogger("test_otel_logging_cleartext")
    cls_logger.handlers.clear()
    with caplog.at_level(logging.WARNING):
        configure_otel_logging(cls_logger)
    return cls_logger


def test_cleartext_endpoint_with_headers_is_refused(
    monkeypatch: pytest.MonkeyPatch, *, caplog: pytest.LogCaptureFixture
) -> None:
    """Credentials + an off-host http:// endpoint -> no handler is attached."""
    cls_logger = _configure_cleartext_with_headers(monkeypatch, caplog=caplog)
    assert cls_logger.handlers == []


def test_cleartext_endpoint_with_headers_warns(
    monkeypatch: pytest.MonkeyPatch, *, caplog: pytest.LogCaptureFixture
) -> None:
    """The refusal is announced: a silent refusal looks like an exporter that never delivers."""
    _configure_cleartext_with_headers(monkeypatch, caplog=caplog)
    assert "cleartext" in caplog.text


def test_cleartext_endpoint_with_headers_never_logs_the_secret(
    monkeypatch: pytest.MonkeyPatch, *, caplog: pytest.LogCaptureFixture
) -> None:
    """The warning names the problem without echoing the credential."""
    _configure_cleartext_with_headers(monkeypatch, caplog=caplog)
    assert "secret-token" not in caplog.text


def test_loopback_cleartext_endpoint_with_headers_is_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Credentials over http://localhost are NOT refused — the documented local-dev path.

    The guard's other direction. docker-compose.otel-collector.yml serves
    http://localhost:4318, so a blanket "https or refuse" would break this seam's own
    quickstart; the traffic never leaves the machine, so there is nothing on the path to
    read the header.
    """
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_HEADERS", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=Bearer secret-token")
    cls_logger = logging.getLogger("test_otel_logging_loopback")
    cls_logger.handlers.clear()

    configure_otel_logging(cls_logger)

    assert cls_logger.handlers != []


def test_signal_specific_endpoint_alone_enables_export(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only OTEL_EXPORTER_OTLP_LOGS_ENDPOINT set -> export still starts.

    The signal-specific variable OVERRIDES the generic one per the OTel spec, so a guard
    reading only the generic name returns early and the project gets no export at all while
    having configured one — a silent wrong answer with no error anywhere.
    """
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_HEADERS", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_HEADERS", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", "http://localhost:4318")
    cls_logger = logging.getLogger("test_otel_logging_signal_specific")
    cls_logger.handlers.clear()

    configure_otel_logging(cls_logger)

    assert cls_logger.handlers != []


def test_unparseable_endpoint_with_credentials_is_refused_not_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """🔴 The should-fail witness: a malformed endpoint must be REFUSED, never raise.

    `urlsplit("http://[").hostname` raises ValueError ("Invalid IPv6 URL"), and this guard runs
    BEFORE `_install_otel_handler`'s own exception handler — so the crash reached
    `configure_otel_logging`'s callers, which the generated startup code invokes directly.
    Refusing (no handler) is the safe direction: credentials must never ride an endpoint we
    could not even parse.
    """
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_LOGS_HEADERS", raising=False)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://[")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "authorization=Bearer secret-token")
    cls_logger = logging.getLogger("test_otel_logging_unparseable_endpoint")
    cls_logger.handlers.clear()

    configure_otel_logging(cls_logger)

    assert cls_logger.handlers == []


@pytest.mark.parametrize(
    ("str_endpoint", "bool_has_headers", "bool_expected"),
    [
        ("http://collector.example:4318", True, True),
        ("http://localhost:4318", True, False),
        ("http://127.0.0.1:4318", True, False),
        ("http://[::1]:4318", True, False),
        ("https://collector.example:4318", True, False),
        ("http://collector.example:4318", False, False),
        ("", True, False),
        ("", False, False),
        ("http://[", True, True),
        ("https://[", True, True),
        ("http://[", False, False),
    ],
)
def test_is_cleartext_with_credentials_truth_table(
    str_endpoint: str, *, bool_has_headers: bool, bool_expected: bool
) -> None:
    """Pin the predicate: off-host cleartext or unparseable endpoint, with headers, is refused."""
    assert (
        _is_cleartext_with_credentials(str_endpoint, bool_has_headers=bool_has_headers)
        is bool_expected
    )
