"""Classical unit tests for the neutral BOOK_RESOLVER_CMD client hook."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _lib.book_client import (
    BookReadOptions,
    BookResolverConfig,
    BookResolverError,
    dispatch_book_command,
    parse_book_resolver_cmd,
    render_book_get_markdown,
    render_book_read_markdown,
    render_book_search_markdown,
    run_book_get,
    run_book_read,
    run_book_search,
)
from _lib.models import OutputFormat


def _write_stub(tmp_path: Path, body: str) -> BookResolverConfig:
    script = tmp_path / "stub_book_resolver.py"
    script.write_text(body, encoding="utf-8")
    return BookResolverConfig(cmd=(sys.executable, str(script)), timeout_s=10.0)


def test_parse_book_resolver_cmd() -> None:
    assert parse_book_resolver_cmd("") is None
    assert parse_book_resolver_cmd("   ") is None
    cfg = parse_book_resolver_cmd('uv run --no-project "some/tool.py"', timeout_s=20.0)
    assert cfg == BookResolverConfig(
        cmd=("uv", "run", "--no-project", "some/tool.py"),
        timeout_s=20.0,
    )


def test_book_search_get_read_happy_paths_and_rendering(tmp_path: Path) -> None:
    cfg = _write_stub(
        tmp_path,
        """
import json, sys
cmd = sys.argv[1]
if cmd == "search":
    out = {
        "page": 1,
        "total_files": "1",
        "has_more": False,
        "results": [{
            "id": "Item#1",
            "title": "Solid State Chemistry",
            "authors": "West, A.",
            "year": "2014",
            "extension": "pdf",
            "isbns": ["9781119942948"],
        }],
    }
elif cmd == "get":
    out = {
        "id": sys.argv[2],
        "saved_path": "/tmp/item_1.pdf",
        "size_bytes": 1234,
        "extension": "pdf",
        "verified": True,
    }
else:
    out = {
        "extractable": True,
        "outline": [{"index": 1, "title": "Intro", "level": 1, "page": 1}],
        "matches": [{"page": 2, "snippet": "lattice parameter"}],
        "text": "Sample excerpt.",
        "has_more": True,
        "cursor": "c2",
    }
print(json.dumps(out))
""",
    )
    s_res = run_book_search(config=cfg, query="solid state", limit=5, page=1, year_from=2000)
    s_md = render_book_search_markdown(s_res)
    assert "Item#1" in s_md
    assert "Solid State Chemistry" in s_md
    assert "9781119942948" in s_md

    g_res = run_book_get(config=cfg, book_id="Item#1", output_dir=tmp_path)
    g_md = render_book_get_markdown(g_res)
    assert "item_1.pdf" in g_md
    assert "Verified:" in g_md

    r_res = run_book_read(
        config=cfg,
        book_id="Item#1",
        options=BookReadOptions(outline=True, find="lattice"),
    )
    r_md = render_book_read_markdown(r_res)
    assert "UNTRUSTED THIRD-PARTY CONTENT" in r_md
    assert "Intro" in r_md
    assert "lattice parameter" in r_md
    assert "cursor: `c2`" in r_md


def test_book_resolver_hides_stderr_handles_invalid_json_and_timeout(tmp_path: Path) -> None:
    fail_cfg = _write_stub(
        tmp_path,
        "import sys\nsys.stderr.write('SENSITIVE_BACKEND_MARKER\\n')\nsys.exit(3)\n",
    )
    with pytest.raises(BookResolverError, match="exit=3") as exc_fail:
        run_book_search(config=fail_cfg, query="x")
    assert "SENSITIVE_BACKEND_MARKER" not in str(exc_fail.value)

    bad_json_cfg = _write_stub(tmp_path, "print('not json')\n")
    with pytest.raises(BookResolverError, match="invalid JSON"):
        run_book_search(config=bad_json_cfg, query="x")

    slow_cfg = BookResolverConfig(
        cmd=_write_stub(tmp_path, "import time\ntime.sleep(30)\n").cmd,
        timeout_s=0.4,
    )
    with pytest.raises(BookResolverError, match="TimeoutExpired"):
        run_book_search(config=slow_cfg, query="x")


def test_dispatch_book_command_unconfigured_exits_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("_lib.book_client._get_env_secret", lambda _name: "")
    args = argparse.Namespace(
        subcommand="book-search",
        query="x",
        limit=5,
        page=1,
        year_from=None,
        year_to=None,
        topics=None,
        output_format=OutputFormat.MARKDOWN,
        output=None,
        timeout=5.0,
    )
    with pytest.raises(SystemExit) as exc_info:
        dispatch_book_command(args)
    assert exc_info.value.code == 2


@pytest.mark.parametrize(
    ("stderr_text", "expected_hint"),
    [
        ("Request timed out after 60s", "timeout"),
        ("HTTP 429 Too Many Requests", "rate_limit"),
        ("Blocked by Cloudflare captcha challenge", "captcha_or_blocked"),
        ("HTTP 404 item not found", "not_found"),
        ("TLS handshake EOF on upstream mirror", "network"),
        ("Permission denied while writing file", "io_or_disk"),
        ("Unexpected internal fault", "unclassified"),
        ("", "unclassified"),
    ],
)
def test_book_get_classifies_stderr_without_leaking_raw_output(
    tmp_path: Path,
    stderr_text: str,
    expected_hint: str,
) -> None:
    canary = "CANARY_RAW_STDERR_MARKER"
    url_canary = "https://private-mirror.example/internal"
    payload = f"{stderr_text} {canary} {url_canary}" if stderr_text else ""
    cfg = _write_stub(tmp_path, f"import sys\nsys.stderr.write({payload!r})\nsys.exit(3)\n")

    with pytest.raises(BookResolverError) as exc_info:
        run_book_get(config=cfg, book_id="Book#1")

    msg = str(exc_info.value)
    assert f"exit=3, hint={expected_hint}" in msg
    assert canary not in msg
    assert url_canary not in msg


def test_book_get_passes_timeout_via_env(tmp_path: Path) -> None:
    cfg = _write_stub(
        tmp_path,
        """
import json, os, sys
val = os.environ.get("BOOK_RESOLVER_TIMEOUT_S", "")
if val != "42.5":
    sys.stderr.write("wrong timeout env")
    sys.exit(3)
print(json.dumps({
    "id": sys.argv[2],
    "saved_path": "/tmp/item.epub",
    "size_bytes": 10,
    "extension": "epub",
    "verified": True,
}))
""",
    )
    cfg = BookResolverConfig(cmd=cfg.cmd, timeout_s=42.5)
    res = run_book_get(config=cfg, book_id="Book#1")
    assert res["verified"] is True
