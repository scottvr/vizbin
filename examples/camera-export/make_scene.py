#!/usr/bin/env python3
"""Encode the test scene that make_export.py packs. You don't need to run this.

    python examples/camera-export/make_scene.py      (needs ffmpeg with libx265)

It draws a speckled wall with moving test patterns, cuts it the way the
camera did (nine tiles and two small copies of the whole picture), and stores the H.265 streams
in scene.zip. The result is committed, so that a different encoder version can't change
the numbers quoted in the docs.
"""

import os
import re
import subprocess
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
FRAMES = 120
SCENE = ("color=0x5a6a60:s=2560x1440:r=30,noise=alls=14:all_seed=7,format=yuv420p[wall];"
         "testsrc2=s=480x270:r=30[clock];smptebars=s=320x180:r=30[bars];"
         "[wall][clock]overlay=x='mod(200+n*9,2080)':y=560[a];"
         "[a][bars]overlay=x=1900:y='mod(n*5,1260)',format=yuv420p,split=11")
X265 = ("log-level=error:aud=1:repeat-headers=1:keyint=60:min-keyint=60:scenecut=0:"
        "bframes=0:slices=3:ctu=32:info=0")


def cuts() -> dict[int, str]:
    """Stream id -> crop or scale. The ids are the ones the export uses; 3 is not used."""
    out = {1: "scale=640:360", 2: "scale=320:180"}
    xs = [(0, 848), (848, 848), (1696, 864)]
    for row in range(3):
        for col, (x, w) in enumerate(xs):
            n = row * 3 + col
            out[n + 3 if n else 0] = f"crop={w}:480:{x}:{row * 480}"
    return out


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        graph, outs = SCENE, []
        for sid in cuts():
            graph += f"[s{sid}]"
        for sid, cut in cuts().items():
            graph += f";[s{sid}]{cut}[v{sid}]"
            outs += ["-map", f"[v{sid}]", "-frames:v", str(FRAMES), "-c:v", "libx265",
                     "-crf", "36", "-x265-params", X265, os.path.join(tmp, f"{sid}.h265")]
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex", graph, *outs], check=True)
        with zipfile.ZipFile(os.path.join(HERE, "scene.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            for sid in cuts():
                with open(os.path.join(tmp, f"{sid}.h265"), "rb") as fh:
                    data = fh.read()
                assert sum(u[0] >> 1 == 35 for u in re.split(b"\0\0\0?\1", data)[1:]) == FRAMES
                z.writestr(zipfile.ZipInfo(f"{sid}.h265", (2019, 3, 8, 6, 0, 0)), data)


if __name__ == "__main__":
    main()
