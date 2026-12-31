from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_loading_never_blocks_app():
    js = (ROOT / "public" / "app.js").read_text()
    assert "AbortController" in js and "timeoutMs: 8000" in js
    assert "Promise.allSettled" in js
    assert "tap to retry" in js
    html = (ROOT / "public" / "index.html").read_text()
    assert "app.js?v=" in html  # cache-busting, no stale JS on phone
