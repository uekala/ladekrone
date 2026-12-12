"""Stylesheets von Karte und Web-App: keine kaputten Stellen."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
APP_CSS = ROOT / "collector" / "ladekrone_collector" / "webapp" / "app.css"
CARD_JS = ROOT / "custom_components" / "ladekrone" / "frontend" / "ladekrone-card.js"


def _card_style() -> str:
    match = re.search(r"const STYLE = `(.*?)`;", CARD_JS.read_text(encoding="utf-8"), re.S)
    assert match, "STYLE der Karte nicht gefunden"
    return match.group(1)


STYLES = {"web-app": APP_CSS.read_text(encoding="utf-8"), "karte": _card_style()}


@pytest.mark.parametrize("css", STYLES.values(), ids=STYLES.keys())
def test_no_literal_escape_between_rules(css: str) -> None:
    # Ein wörtliches „\n“ statt eines Zeilenumbruchs macht in CSS die folgende Regel unwirksam.
    assert "\\n" not in css


@pytest.mark.parametrize("css", STYLES.values(), ids=STYLES.keys())
def test_braces_are_balanced(css: str) -> None:
    assert css.count("{") == css.count("}")


def test_main_heading_stays_for_screen_readers_with_place() -> None:
    # Mit gewähltem Ort darf die h1 der Startsektion nicht per display:none verschwinden,
    # sonst hat die Seite keine Hauptüberschrift mehr.
    css = STYLES["web-app"]
    rule = re.search(r"\.has-place \.start\s*\{([^}]*)\}", css)
    assert rule, "Regel für .has-place .start fehlt"
    assert "display:none" not in rule.group(1).replace(" ", "")


def _luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("css", STYLES.values(), ids=STYLES.keys())
def test_focus_ring_is_visible_in_light_and_dark(css: str) -> None:
    # Erster Treffer: helles Design, zweiter: dunkles. WCAG verlangt für den Fokusrahmen 3:1.
    focus = re.findall(r"--focus:(#[0-9A-Fa-f]{6})", css)
    paper = re.findall(r"--paper:(#[0-9A-Fa-f]{6})", css)
    assert len(focus) == len(paper) == 2
    assert "var(--focus)" in css
    for ring, background in zip(focus, paper, strict=True):
        assert _contrast(ring, background) >= 3


DARK_MARKERS = {"web-app": "@media (prefers-color-scheme:dark)", "karte": ":host([dark])"}
TEXT_PAIRS = [
    ("ink", "paper"),
    ("ink", "wash"),
    ("muted", "paper"),
    ("muted", "wash"),
    ("link", "paper"),
    ("link", "wash"),
    ("later-ink", "later"),
    ("danger", "paper"),
    ("danger", "wash"),
]


@pytest.mark.parametrize("name", STYLES.keys())
def test_text_contrast_in_light_and_dark(name: str) -> None:
    # WCAG AA verlangt für normalen Text 4,5:1, im hellen wie im dunklen Design.
    head, marker, tail = STYLES[name].partition(DARK_MARKERS[name])
    assert marker, "dunkles Design nicht gefunden"
    pattern = r"--([a-z-]+):(#[0-9A-Fa-f]{6})"
    light = dict(re.findall(pattern, head))
    dark = {**light, **dict(re.findall(pattern, tail.split("}", 1)[0]))}
    checked = 0
    for colors in (light, dark):
        for text, background in TEXT_PAIRS:
            if text in colors and background in colors:
                checked += 1
                assert _contrast(colors[text], colors[background]) >= 4.5, (name, text, background)
    assert checked >= 14
