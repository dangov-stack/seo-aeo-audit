"""Run: python -m pytest tests  (starts a local web server on 127.0.0.1:8765)"""
import functools, http.server, os, sys, threading, pathlib
import pytest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import audit

SITE = pathlib.Path(__file__).parent / "site"

@pytest.fixture(scope="module", autouse=True)
def server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SITE))
    handler.log_message = lambda *a, **k: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 8765), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start()
    yield
    httpd.shutdown()

def test_full_run(tmp_path):
    out = tmp_path / "r"
    assert audit.main(["--sitemap", "http://127.0.0.1:8765/sitemap.xml", "--out", str(out), "--check-links", "--pause", "0"]) == 0
    md = (tmp_path / "r.md").read_text(encoding="utf-8")
    csv_text = (tmp_path / "r.csv").read_text(encoding="utf-8")
    assert "Pages checked: 3" in md
    assert "robots.txt: found" in md and "llms.txt: not found" in md
    assert "missing.html -> 404" in md
    assert "title shared with 1 other page(s)" in csv_text
    assert "1 JSON-LD block(s) do not parse" in csv_text
    assert "2 <h1> tags" in csv_text and "0 <h1> tags" in csv_text
    assert "page is noindex" in csv_text
    assert "1 image(s) without alt text" in csv_text
