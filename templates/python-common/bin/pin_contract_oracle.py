"""Pin a data contract's columns to a source oracle — generate, never transcribe.

Extracts the **header** of a real downloaded artifact and prints it as a Python tuple (ready to
paste as a ``FileContract.tuple_required``), and optionally writes it verbatim as a header-only
fixture under ``tests/fixtures/`` for the ``contract.tuple_required == oracle`` assertion.

Why a tool: the whole anti-tautology point is that the contract's columns are *derived from the
bytes the source produced*, not hand-typed to match the contract you already wrote. Run this
against the real artifact, paste the tuple, and commit the header fixture — the fixture and the
contract then encode two independently-produced facts that a test can compare.

Operates on a **local file** (download the artifact first, then point this at it) so the tool
needs no network and never touches the socket-blocked test path. Header-only output carries no
data rows, so it is safe to commit even when the artifact holds personal data (CPF/CNPJ).

Usage
-----
    python bin/pin_contract_oracle.py <artifact.csv> [--sep ';'] [--encoding utf-8-sig] \
        [--header-row N] [--write tests/fixtures/<source_key>__header.csv]

``--header-row`` skips a free-text preamble by the same rule as ``int_header_row`` in
``utils.tabular_reader.read_table``: N physical lines, blank ones included. A line after them is
blank when it holds only spaces and tabs other than the delimiter, as for pandas.
"""

import argparse
import pathlib
import sys


def read_header(
    path_file: pathlib.Path, *, str_sep: str, str_encoding: str, int_header_row: int = 0
) -> tuple[str, ...]:
    """Return the first non-empty line after the preamble as a tuple of stripped column names.

    Parameters
    ----------
    path_file : pathlib.Path
        The downloaded artifact (CSV / delimited text).
    str_sep : str
        Column delimiter.
    str_encoding : str
        Text encoding to decode the file with.
    int_header_row : int, optional
        Physical lines of preamble to skip first, blank ones included (default ``0``).

    Returns
    -------
    tuple of str
        The header columns, in the file's own order.

    Raises
    ------
    ValueError
        If ``int_header_row`` is negative or no non-empty line follows the preamble.
    """
    if int_header_row < 0:
        raise ValueError(f"int_header_row must be >= 0, got {int_header_row}")
    with path_file.open(encoding=str_encoding) as fh:
        for _ in range(int_header_row):
            fh.readline()
        for str_line in fh:
            if str_line.strip(" \t\r\n".replace(str_sep, "")):
                return tuple(cell.strip() for cell in str_line.rstrip("\n").split(str_sep))
    raise ValueError(f"no non-empty header line in {path_file}")


def main() -> int:
    """Parse arguments, print the header tuple, and optionally write the fixture.

    Returns
    -------
    int
        Process exit code (0 on success).
    """
    parser = argparse.ArgumentParser(description="Pin a contract's columns to a source oracle.")
    parser.add_argument("artifact", type=pathlib.Path, help="path to the downloaded artifact")
    parser.add_argument("--sep", default=";", help="column delimiter (default ';')")
    parser.add_argument(
        "--encoding", default="utf-8-sig", help="text encoding (default utf-8-sig)"
    )
    parser.add_argument(
        "--header-row", type=int, default=0, help="preamble lines to skip (default 0)"
    )
    parser.add_argument(
        "--write",
        type=pathlib.Path,
        default=None,
        help="also write the header line verbatim to this fixture path",
    )
    args = parser.parse_args()

    tuple_header = read_header(
        args.artifact,
        str_sep=args.sep,
        str_encoding=args.encoding,
        int_header_row=args.header_row,
    )
    print("tuple_required = (")
    for str_col in tuple_header:
        print(f'    "{str_col}",')
    print(")")

    if args.write is not None:
        args.write.parent.mkdir(parents=True, exist_ok=True)
        args.write.write_text(args.sep.join(tuple_header) + "\n", encoding="utf-8")
        print(f"\nWrote header fixture: {args.write}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
