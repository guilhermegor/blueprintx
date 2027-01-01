"""Build a UNION CA bundle: the corporate proxy CA plus everything already trusted.

Used by ``bin/lib/bootstrap.sh::build_union_ca_bundle`` on networks behind a TLS-inspecting
proxy. Reads ``BX_CA_CORPORATE`` (the proxy's certificate) and ``BX_CA_OUT`` (where to
write), prints the number of certificates written, and exits non-zero rather than producing
a bundle that would narrow the host's trust.

⚠️ WHY THIS IS A FILE AND NOT A HEREDOC. It lived inside a shell function as a
``"$PYTHON" - <<'PYEOF'`` block: six lines of shell wrapping ~66 lines of security-relevant
Python that ruff never linted, mypy never checked, and no unit test could import. It is
covered behaviourally through the shell seam by
``tests/integration/test_bin_scripts.py::test_corporate_ca_bundle_is_a_union_not_a_replacement``
and its refusal sibling, which is why extracting it is verifiable rather than hopeful.

THE INVARIANT THIS FILE EXISTS TO KEEP: a bundle containing only the corporate CA is a
REPLACEMENT wearing the word "union". Writing one would narrow the trust store to a single
certificate — the exact defect this function was written to remove, arrived at from the
other direction — so that case fails loudly and leaves TLS untouched.

SOURCES READ: ``BX_CA_CORPORATE``; the files named by ``PIP_CERT``, ``REQUESTS_CA_BUNDLE``,
``SSL_CERT_FILE`` and ``CURL_CA_BUNDLE``; ``certifi``, when installed; and the roots Python
loads by default, read without ``SSL_CERT_FILE``. IGNORED: a previous ``BX_CA_OUT``, and the
certificates of a CA directory, which Python loads only on demand.
"""

from __future__ import annotations

import os
import pathlib
import re
import ssl
import sys


TUPLE_CA_ENV_VARS = ("PIP_CERT", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "CURL_CA_BUNDLE")

RE_PEM_BLOCK = re.compile(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", re.DOTALL)


def collect_sources(str_corporate: str, *, path_out: pathlib.Path) -> list:
    """Return the corporate certificate and the CA files the environment names, in that order.

    Order matters: index 0 is the corporate CA, so the caller can tell "trust we added"
    from "trust that was already there".

    Parameters
    ----------
    str_corporate : str
        Path to the corporate proxy's certificate.
    path_out : pathlib.Path
        Where the union will be written.

    Returns
    -------
    list
        Candidate paths; not all of them necessarily exist.
        Items: ``str``.
    """
    list_sources = [str_corporate]

    for str_var in TUPLE_CA_ENV_VARS:
        str_existing = os.environ.get(str_var, "")
        if str_existing and pathlib.Path(str_existing) != path_out:
            list_sources.append(str_existing)

    return list_sources


def read_public_roots() -> tuple:
    """Return the public roots, from ``certifi`` and from this Python, as PEM text.

    ``SSL_CERT_FILE`` is dropped first: it redirects Python's default roots, often to the
    corporate CA itself, and the file it names is already a source.

    Returns
    -------
    tuple
        ``(str_certifi, str_system)``; each is empty when there are none.
    """
    os.environ.pop("SSL_CERT_FILE", None)
    list_der = ssl.create_default_context().get_ca_certs(binary_form=True)
    str_system = "".join(map(ssl.DER_cert_to_PEM_cert, list_der))

    try:
        import certifi  # noqa: PLC0415 -- optional dependency, imported lazily
    except ModuleNotFoundError:
        print("certifi not importable — union built without it", file=sys.stderr)
        return "", str_system
    return read_source(certifi.where()), str_system


def read_source(str_source: str) -> str:
    """Return the text of a CA file, empty when it does not exist.

    Parameters
    ----------
    str_source : str
        Path to the file.

    Returns
    -------
    str
        The content.
    """
    path_source = pathlib.Path(str_source)
    if not path_source.is_file():
        return ""
    return path_source.read_text(encoding="utf-8", errors="replace")


def index_certificates(str_text: str) -> dict:
    """Return the certificates of a PEM text, keyed by their content without white space.

    Parameters
    ----------
    str_text : str
        PEM text with any number of certificates.

    Returns
    -------
    dict
        ``{content: PEM block}``, in the order of the text.
    """
    return {"".join(str_block.split()): str_block for str_block in RE_PEM_BLOCK.findall(str_text)}


def merge_certificates(list_sources: list) -> tuple:
    """Merge the certificates of every source and of the public roots.

    A copy or a part of the corporate file is no other trust. A corporate file that holds all of
    ``certifi``'s roots, or all of the system's, and more besides, already is a full bundle.

    Parameters
    ----------
    list_sources : list
        Candidate paths, corporate certificate at index 0.
        Items: ``str``.

    Returns
    -------
    tuple
        ``(list_blocks, bool_narrow)`` — the unique PEM blocks, corporate ones first, and
        whether they hold no trust besides the corporate one.
    """
    dict_corporate = index_certificates(read_source(list_sources[0]))
    list_public = [index_certificates(str_text) for str_text in read_public_roots()]
    dict_union = dict(dict_corporate)
    dict_union.update(index_certificates("\n".join(map(read_source, list_sources[1:]))))
    for dict_public in list_public:
        dict_union.update(dict_public)

    bool_full_bundle = any(
        dict_public and dict_public.keys() < dict_corporate.keys() for dict_public in list_public
    )
    bool_narrow = dict_union.keys() == dict_corporate.keys() and not bool_full_bundle
    return list(dict_union.values()), bool_narrow


def is_loadable(str_pem: str) -> bool:
    """Tell whether OpenSSL accepts the certificates; one bad block makes it reject a bundle.

    Parameters
    ----------
    str_pem : str
        PEM certificates.

    Returns
    -------
    bool
        False when there is none, or one is malformed.
    """
    try:
        ssl.create_default_context().load_verify_locations(cadata=str_pem)
    except (ssl.SSLError, TypeError, ValueError):
        return False
    return True


def main() -> int:
    """Write the union bundle, or refuse and explain why.

    Returns
    -------
    int
        0 after writing, 1 when the corporate file has no certificate, a certificate is
        malformed, or the union would be a replacement.
    """
    path_out = pathlib.Path(os.environ["BX_CA_OUT"])
    list_sources = collect_sources(os.environ["BX_CA_CORPORATE"], path_out=path_out)
    list_blocks, bool_narrow = merge_certificates(list_sources)

    bool_corporate = bool(index_certificates(read_source(list_sources[0])))
    if not (bool_corporate and is_loadable("\n".join(list_blocks))):
        print(
            "Refusing to write a CA bundle: the corporate file has no PEM certificate (DER is "
            "not read), or a CA file holds a malformed one.",
            file=sys.stderr,
        )
        return 1

    if bool_narrow:
        print(
            "Refusing to write a CA bundle containing ONLY the corporate certificate: that "
            "narrows the trust store instead of widening it. Install certifi (pip install "
            "certifi) or point PIP_CERT/REQUESTS_CA_BUNDLE at the host's CA bundle, then retry.",
            file=sys.stderr,
        )
        return 1

    path_out.parent.mkdir(parents=True, exist_ok=True)
    path_out.write_text("\n".join(list_blocks) + "\n", encoding="utf-8")
    print(len(list_blocks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
