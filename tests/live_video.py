"""Offline order test for PointDesk. Every pair has identical endpoints and frame multisets."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import random
import re
from statistics import median
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pointdesk"))
from omni import Omni, MODEL, REVISION

ROWS = {
    "swatch": ("Which color appeared {when} in the preview?", [
        ("red", "blue"), ("green", "orange"), ("blue", "yellow"), ("red", "green")]),
    "pointer": ("Which button did the cyan pointer ring visit {when}?", [
        ("Save", "Cancel"), ("Send", "Delete"), ("Copy", "Move"), ("Undo", "Redo")]),
    "tabs": ("Which tab was highlighted in blue {when}?", [
        ("Home", "Files"), ("Inbox", "Sent"), ("Drafts", "Trash"), ("Work", "Notes")]),
    "alert": ("Which message appeared {when}?", [
        ("Saved", "Offline"), ("Failed", "Retrying"), ("Updated", "Error"), ("Paused", "Ready")]),
    "field": ("Which text appeared in the search field {when}?", [
        ("lemon", "apple"), ("winter", "summer"), ("Paris", "London"), ("tea", "coffee")]),
    "motion": ("Two folders lit up in sequence. In which direction did the light move?", [
        ("left", "right")] * 4),
}
SYSTEM = "Answer the two-choice question about the screen. Return just one of the two choices."


def draw(kind, options, state, variant):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (512, 288), "#edf1f6")
    d = ImageDraw.Draw(img)
    def text(x, y, line, size=30, color="#192943"):
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", size)
        d.text((x, y), line, font=font, fill=color, anchor="mm")
    headings = dict(swatch="Preview", pointer="Edit", tabs="Workspace",
                    alert="Sync", field="Search", motion="Folders")
    text(256, 40, headings[kind], 22)
    if kind == "swatch":
        d.rounded_rectangle((88, 84, 424, 250), 18, fill=options[state] if state is not None else "white")
    if kind in ("tabs", "pointer", "motion"):
        for i in range(2):
            x = 140 + i * 232
            y = 110 if kind == "tabs" else 152
            selected = state == i and kind != "pointer"
            d.rounded_rectangle((x-100, y-44, x+100, y+44), 12, fill="#1c54d1" if selected else "white")
            label = (("Docs", "Photos"), ("Mail", "Music"), ("News", "Art"), ("Web", "Code"))[variant][i]
            text(x, y, label if kind == "motion" else options[i], color="white" if selected else "#192943")
            if state == i and kind == "pointer":
                d.ellipse((x-24, y+4, x+24, y+52), outline="#05b7d3", width=7)
    if kind in ("alert", "field"):
        d.rounded_rectangle((57, 105, 455, 212), 20, fill="#1e3556" if kind == "alert" else "white")
        if state is not None:
            text(256, 158, options[state], 39, "white" if kind == "alert" else "#192943")
    return img


def cases():
    import numpy as np
    for kind, (template, rows) in ROWS.items():
        for i, options in enumerate(rows):
            frames = [np.array(draw(kind, options, s, i)) for s in (None, 0, 1)]
            choices = options if i in (0, 3) else options[::-1]
            when = "first" if i < 2 else "last"
            prompt = template.format(when=when) + " " + " or ".join(choices) + "?"
            pair = []
            for j in (0, 1):
                clip = np.stack([frames[k] for k in (0, 0, j+1, j+1, 2-j, 2-j, 0, 0)])
                last = when == "last" or kind == "motion"
                goal = options[1-j if last else j]
                pair.append((clip, goal))
            a, b = (entry[0] for entry in pair)
            assert np.array_equal(a, b[::-1]) and np.array_equal(a[0], b[-1])
            assert not np.array_equal(a, b) and pair[0][1] != pair[1][1]
            for clip, goal in pair:
                yield kind, i, prompt, clip, goal


def report(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["mode"], r["kind"]].append(r)
        groups[r["mode"], "overall"].append(r)
    for (mode, kind), results in sorted(groups.items()):
        pairs = defaultdict(list)
        for r in results:
            pairs[r["kind"], r["variant"]].append(r["hit"])
        paired = [all(v) for v in pairs.values() if len(v) == 2]
        print(mode, kind, str(sum(r["hit"] for r in results))+"/"+str(len(results)),
              "both", str(sum(paired))+"/"+str(len(paired)),
              "median", round(median(r["seconds"] for r in results), 2))


def run(args):
    from PIL import Image
    import mlx.core as mx
    start = time.monotonic()
    model = Omni()
    print(json.dumps(dict(model=MODEL, revision=REVISION, load=round(time.monotonic()-start, 3),
                          fps=2, frames=8, system=SYSTEM)), flush=True)
    trials = [(mode, c) for c in cases() for mode in args.modes]
    random.Random(182).shuffle(trials)
    for mode, (kind, i, prompt, clip, goal) in trials:
        if mode == "video":
            media = dict(video=clip)
        elif mode == "static":
            media = dict(video=clip[[-1] * len(clip)])
        else:
            media = dict(images=[Image.fromarray(clip[-1])])
        before = time.monotonic()
        raw = model.infer(SYSTEM, prompt, limit=14, **media)
        seconds = time.monotonic()-before
        guess = re.sub(r"""[\s.,!?'"`]+""", "", raw).casefold()
        print(json.dumps(dict(mode=mode, kind=kind, variant=i, prompt=prompt, goal=goal,
                              clip_id=hashlib.sha256(clip.tobytes()).hexdigest()[:16],
                              hit=guess==goal.casefold(), response=raw, seconds=round(seconds, 3),
                              peak_mlx_gb=round(mx.get_peak_memory()/1e9, 3))), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--modes", nargs="+", choices=["video", "last", "static"], default=["video", "last"])
    args = parser.parse_args()
    if args.report:
        report([r for r in map(json.loads, args.report.read_text().splitlines()) if "mode" in r])
    else:
        run(args)
