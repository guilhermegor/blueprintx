"""E-mail sending orchestration — resolve dispatch policy, then hand off to an injected sender.

The seam a caller uses to send ONE e-mail block: it asks :func:`utils.email.dispatch.resolve_
dispatch` whether the block may send at all, converts the body via
:func:`utils.email.html_body.to_html_body`, and — only when dispatch allows it — calls the
injected ``fn_send_email`` (typically a concrete ``EmailHandler.send_email`` bound method) with
the resolved auto-send flag.

The sender is **injected as a callable**, not as the ``EmailHandler`` port type: this module
ships unconditionally to every tier's ``utils/`` (blueprintx#121), while the port lives beside
its adapters (``chassis.email.domain.ports`` in DDD, ``utils.email.domain.ports`` in MVC via the
webhook-style prefix rewrite) — a location that differs by layout. Importing either would tie
this always-shipped seam to one layout's optional package.
"""

from __future__ import annotations

from logging import Logger
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from utils.email.dispatch import resolve_dispatch
from utils.email.html_body import to_html_body
from utils.logs import log_message


if TYPE_CHECKING:
    from typing import TypeVar

    _F = TypeVar("_F")

    def type_checker(fn: _F) -> _F:
        """Type-only stub — see src/utils/CLAUDE.md.

        Parameters
        ----------
        fn : _F
            The callable the runtime decorator would wrap.

        Returns
        -------
        _F
            ``fn`` unchanged; the runtime decorator is imported in the ``else`` branch.
        """
else:
    try:
        from utils.typing import type_checker
    except ModuleNotFoundError:
        from chassis.typing import type_checker


@runtime_checkable
class SendEmailFn(Protocol):
    """The sender's call shape — ``EmailHandler.send_email`` with every argument by keyword."""

    def __call__(  # noqa: PLR0913 -- mirrors the EmailHandler port
        self,
        *,
        str_subject: str,
        list_to: list[str],
        list_cc: list[str],
        str_body: str,
        list_attachments: list[str],
        bool_auto_send: bool,
    ) -> bool:
        """Dispatch one e-mail and report whether it was sent."""
        ...


@type_checker
def send_email_block(  # noqa: PLR0913 — one orchestration call, each argument a real option
    fn_send_email: SendEmailFn,
    *,
    str_block_key: str,
    str_subject: str,
    list_to: list[str],
    list_cc: list[str],
    str_body: str,
    list_attachments: list[str] | None = None,
    logger: Logger | None = None,
) -> bool:
    """Send one e-mail block, gated by :func:`utils.email.dispatch.resolve_dispatch`.

    Parameters
    ----------
    fn_send_email : SendEmailFn
        The concrete sender, matching ``EmailHandler.send_email``'s signature — pass a bound
        method such as ``cls_handler.send_email``.
    str_block_key : str
        The ``emails.yaml`` block key controlling this send's dispatch policy.
    str_subject : str
        Subject line.
    list_to : list of str
        Primary recipients.
    list_cc : list of str
        Carbon-copy recipients.
    str_body : str
        Plain-text (or HTML) body; converted via :func:`utils.email.html_body.to_html_body`.
    list_attachments : list of str | None, optional
        File paths to attach; ``None`` sends none.
    logger : logging.Logger | None, optional
        Run logger, forwarded to :func:`~utils.email.dispatch.resolve_dispatch` and used for
        the skip line.

    Returns
    -------
    bool
        ``True`` when ``fn_send_email`` was called and dispatched; ``False`` when the block's
        dispatch policy skipped the send.
    """
    bool_send, bool_auto_send = resolve_dispatch(str_block_key, logger=logger)
    if not bool_send:
        log_message(
            logger,
            str_message=f"[email] block '{str_block_key}' skipped (EMAIL_SEND resolved off)",
            str_level="info",
        )
        return False
    return fn_send_email(
        str_subject=str_subject,
        list_to=list_to,
        list_cc=list_cc,
        str_body=to_html_body(str_body),
        list_attachments=list_attachments or [],
        bool_auto_send=bool_auto_send,
    )
