"""Test support for bin/naccrank.

The tool is an extensionless executable, so it can't be imported normally;
load it under the module name `naccrank` and re-export it here.
"""

import importlib.util
import io
import os
import pathlib
import sys
from contextlib import redirect_stderr, redirect_stdout
from importlib.machinery import SourceFileLoader

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "bin" / "naccrank"
DATA = pathlib.Path(__file__).resolve().parent / "data"
SAMPLE_LOG = DATA / "sample.log"


def _load():
    """Import the extensionless bin/naccrank script as a module.

    Bytecode caching is suppressed for the duration of the load. The invalidation
    check is (mtime, size), and an edit that only reorders lines changes neither
    if it lands in the same second as the previous one -- which is exactly what a
    mutation-testing loop does, and it silently runs the *old* code from
    bin/__pycache__ while the source on disk reads correct.
    """
    if "naccrank" in sys.modules:
        return sys.modules["naccrank"]
    loader = SourceFileLoader("naccrank", str(SCRIPT))
    spec = importlib.util.spec_from_loader("naccrank", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["naccrank"] = mod
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = previous
    return mod


naccrank = _load()


def default_args(argv=()):
    """A parsed argparse namespace, for calling section renderers directly."""
    return naccrank.build_parser().parse_args(list(argv))


def run_cli(argv, stdin=None):
    """Run main() in-process; return (stdout, stderr, exit_code)."""
    out, err = io.StringIO(), io.StringIO()
    saved_stdin = sys.stdin
    if stdin is not None:
        sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = naccrank.main(list(argv))
    finally:
        sys.stdin = saved_stdin
    return out.getvalue(), err.getvalue(), code


def records(text):
    """Parse a log string into records, skipping unrecognized lines."""
    return list(naccrank.iter_records(io.StringIO(text)))


def _layout(section_text):
    """(lines, column spans, ordered headers) of a rendered text section.

    Column spans come from the dashed separator row, so blank cells (an unset
    flag column) stay aligned with their header instead of collapsing away.
    """
    import re

    lines = section_text.rstrip().splitlines()
    spans = [(m.start(), m.end()) for m in re.finditer(r"-+", lines[2])]
    # the last column is right-open: text can run past the separator width
    spans[-1] = (spans[-1][0], None)
    return lines, spans, [lines[1][a:b].strip() for a, b in spans]


def table_headers(section_text):
    """Column headers of a rendered section, in the order they are printed.

    parse_table addresses cells by name, so it cannot see a reordering; use
    this when the order itself is the thing under test.
    """
    return _layout(section_text)[2]


def parse_table(section_text):
    """Parse one rendered text section into (title, list[dict])."""
    lines, spans, heads = _layout(section_text)
    title = lines[0]
    rows = []
    for line in lines[3:]:
        cells = [line[a:b].strip() for a, b in spans]
        row = dict(zip(heads, cells))
        # The flag column has width 0 when no row is flagged, so it drops out
        # of the rendered table entirely; keep it addressable either way.
        row.setdefault("", "")
        rows.append(row)
    return title, rows


def sections(stdout):
    """Split CLI output into sections keyed by title (SUMMARY excluded)."""
    out = {}
    for block in stdout.strip().split("\n\n"):
        # A filter that matches nothing prints no sections at all, so the
        # split yields one empty block rather than none.
        if not block.strip():
            continue
        title = block.splitlines()[0].strip()
        if title.startswith("=") or title == "SUMMARY":
            continue
        out[title] = block
    return out


__all__ = ["naccrank", "default_args", "run_cli", "records", "parse_table",
           "sections", "REPO_ROOT", "SCRIPT", "DATA", "SAMPLE_LOG", "os"]
