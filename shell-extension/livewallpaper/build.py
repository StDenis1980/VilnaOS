#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Puts the live wallpapers together into one page: build.py OUTPUT."""

import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SCENES = ("field", "hole", "pond", "winter", "silk", "rain", "pencil")
# No network and nothing from outside: everything is inside the page.
PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<style>html,body{{margin:0;height:100%;overflow:hidden;background:#000}}canvas{{display:block;width:100%;height:100%}}</style>
</head><body><canvas id="c"></canvas>
<script>
const DATA={data};
const PAINT={{}};
{scripts}
</script></body></html>
"""


def page(here: pathlib.Path = HERE) -> str:
    def read(name: str) -> str:
        return (here / name).read_text(encoding="utf-8")

    common = read("scenes/common.glsl")
    data, scripts = [], [read("scenes/kit.js")]
    for name in SCENES:
        scene = {"id": name, "frag": common + read(f"scenes/{name}.glsl")}
        if (here / f"scenes/{name}_bake.glsl").exists():
            scene["bake"] = common + read(f"scenes/{name}_bake.glsl")
        if name == "pond":
            scripts.append(read("scenes/koi.js"))
        if (here / f"scenes/{name}.js").exists():
            scripts.append(read(f"scenes/{name}.js"))
        data.append(scene)
    scripts.append(read("page.js"))
    return PAGE.format(data=json.dumps(data), scripts="\n".join(scripts))


if __name__ == "__main__":
    pathlib.Path(sys.argv[1]).write_text(page(), encoding="utf-8")
