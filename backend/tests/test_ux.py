from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_loading_never_blocks_app():
    js = (ROOT / "public" / "app.js").read_text()
    assert "AbortController" in js
    assert "Promise.allSettled" in js
    assert "hero-today" not in js  # banner has no Today chip
    html = (ROOT / "public" / "index.html").read_text()
    assert "app.js?v=" in html  # cache-busting, no stale JS on phone


def test_no_dead_buttons_regression():
    js = (ROOT / "public" / "app.js").read_text()
    # Root cause 2026-12-31: fridge setup ran before MAX_FRIDGE_PHOTOS
    # was initialised, crashing the script before Scan was wired.
    assert js.index("const MAX_FRIDGE_PHOTOS = 3") < js.index("setupFridgePhotos")
    assert js.index("const MAX_FRIDGE_PHOTOS = 3") < js.index("safeSetup('fridge photos'")
    assert "safeSetup" in js and "showAppError" in js
    assert "unhandledrejection" in js
    # Streaming falls back when unsupported or no first event.
    assert "canStream" in js and "timedOutWaiting" in js
    assert "12000" in js
    html = (ROOT / "public" / "index.html").read_text()
    # Native label picker for webviews; inputs not display:none/hidden.
    assert 'for="plate-photo-library"' in html
    assert 'for="fridge-photo-camera"' in html
    assert 'id="plate-photo-library" class="visually-hidden-input"' in html
    assert "Loading history" in html
