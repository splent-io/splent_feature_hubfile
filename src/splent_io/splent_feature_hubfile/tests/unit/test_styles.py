"""The workbench's menu opens by its button under a shell that animates menus.

AdminKit slid every open .dropdown-menu in with a transform animation that
fills forwards, which beats the inline transform Popper places a menu with.
The workbench's Download menu swaps it for one that moves nothing, or it
opens over its own button. Its styles are in assets/css/workbench.css.
"""

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2]
STYLESHEET = PACKAGE / "assets" / "css" / "workbench.css"


def _style():
    text = STYLESHEET.read_text(encoding="utf-8")
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def test_the_menus_popper_places_move_nothing_as_they_open():
    style = _style()
    rules = re.findall(
        r"([^{}]+)\{([^{}]*)\}",
        re.sub(r"@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", style),
    )

    for menu in ("#workbench-export-menu",):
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
