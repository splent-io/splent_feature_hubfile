"""The workbench's menus open by their buttons under AdminKit's styles.

AdminKit slides every open .dropdown-menu in with a transform animation that
fills forwards, which beats the inline transform Popper places a menu with.
The workbench's menus (the file picker and the export menu) swap it for one
that moves nothing, or they open over their own buttons. Their styles are
written in templates/hooks/workbench_scripts.html.
"""

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
TEMPLATE = PACKAGE / "templates" / "hooks" / "workbench_scripts.html"


def _style():
    text = TEMPLATE.read_text(encoding="utf-8")
    match = re.search(r"<style\b[^>]*>(.*?)</style>", text, flags=re.S)
    assert match, "the workbench writes no styles"
    return re.sub(r"/\*.*?\*/", "", match.group(1), flags=re.S)


def test_the_menus_popper_places_move_nothing_as_they_open():
    style = _style()
    rules = re.findall(
        r"([^{}]+)\{([^{}]*)\}",
        re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", style),
    )

    for menu in (".file-picker-menu", "#workbench-export-menu"):
        placed = [
            body
            for selector, body in rules
            if any(
                menu in part and ".show" in part and "[data-popper-placement]" in part
                for part in selector.split(",")
            )
        ]
        assert placed, f"no rule for {menu} once Popper places it"
        animation = re.search(r"animation-name:\s*([\w-]+)", placed[0])
        assert animation, f"{menu} keeps AdminKit's animation"
        keyframes = re.search(
            rf"@keyframes\s+{animation.group(1)}\s*\{{((?:[^{{}}]*\{{[^{{}}]*\}})*[^{{}}]*)\}}",
            style,
        )
        assert keyframes, f"no @keyframes {animation.group(1)}"
        assert "transform" not in keyframes.group(1)
