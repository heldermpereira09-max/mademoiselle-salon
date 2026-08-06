import struct
from pathlib import Path

import pytest


IMAGES = Path(__file__).parents[1] / "salon" / "static" / "images"
TEMPLATES = Path(__file__).parents[1] / "salon" / "templates"
STYLESHEET = Path(__file__).parents[1] / "salon" / "static" / "css" / "style.css"


def _png_dimensions(path):
    content = path.read_bytes()
    assert content[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", content[16:24])


def _webp_dimensions(path):
    content = path.read_bytes()
    assert content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    chunk = content[12:16]
    if chunk == b"VP8 ":
        start = 20
        assert content[start + 3:start + 6] == b"\x9d\x01\x2a"
        width, height = struct.unpack("<HH", content[start + 6:start + 10])
        return width & 0x3FFF, height & 0x3FFF
    if chunk == b"VP8L":
        bits = int.from_bytes(content[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        return int.from_bytes(content[24:27], "little") + 1, int.from_bytes(content[27:30], "little") + 1
    raise AssertionError(f"Unsupported WebP chunk: {chunk!r}")


def test_public_images_have_webp_variants_and_safe_size_budget():
    expected = {
        "background": ((1536, 1024), 1_100_000, 175_000),
        "essence": ((640, 640), 200_000, 50_000),
        "logo": ((800, 400), 160_000, 35_000),
        "logo-small": ((240, 120), 15_000, 8_000),
    }

    for name, (dimensions, png_limit, webp_limit) in expected.items():
        png = IMAGES / f"{name}.png"
        webp = IMAGES / f"{name}.webp"
        assert png.is_file() and webp.is_file()
        assert _png_dimensions(png) == dimensions
        assert _webp_dimensions(webp) == dimensions
        assert png.stat().st_size <= png_limit
        assert webp.stat().st_size <= webp_limit

    assert sum(path.stat().st_size for path in IMAGES.iterdir()) <= 1_600_000


def test_public_templates_serve_webp_with_png_fallback_and_intrinsic_dimensions():
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    home = (TEMPLATES / "index.html").read_text(encoding="utf-8")
    welcome = (TEMPLATES / "welcome.html").read_text(encoding="utf-8")

    assert base.count("logo-small.webp") == 2
    assert base.count("logo-small.png") == 2
    assert base.count('width="240" height="120"') == 2
    assert "logo.webp" in home and "logo.png" in home
    assert 'width="800" height="400"' in home
    assert "essence.webp" in home and "essence.png" in home
    assert 'width="640" height="640"' in home
    assert 'loading="lazy"' in home and 'decoding="async"' in home
    assert "background.webp" in home and 'fetchpriority="high"' in home
    assert "logo.webp" in welcome and "background.webp" in welcome


def test_background_css_prefers_webp_and_keeps_png_fallback():
    css = STYLESHEET.read_text(encoding="utf-8")
    assert css.count("background.webp") == 2
    assert css.count("background.png") >= 4
    assert css.count("image-set(") >= 2


@pytest.mark.parametrize(
    "filename",
    ("background.webp", "essence.webp", "logo.webp", "logo-small.webp"),
)
def test_webp_assets_are_served_by_the_application(client, filename):
    response = client.get(f"/static/images/{filename}")
    assert response.status_code == 200
    assert response.content_type == "image/webp"
    assert response.data[:4] == b"RIFF"
