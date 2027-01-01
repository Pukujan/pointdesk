"""Opt-in, offline evaluation on invented UI. No desktop access, clicks or shell tools."""
import argparse
import json
from pathlib import Path
import random
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pointdesk"))
from omni import Omni, MODEL, REVISION

PAGES = [
    ("Draft", ("Save", "Save as", "Cancel", "Delete", "Discard", "Share"), "Save as"),
    ("Export", ("Save", "Cancel", "Save as", "Back", "Preview", "Export"), "Save"),
    ("Schedule", ("Next", "Back", "Cancel", "Continue", "Done", "Reset"), "Continue"),
    ("Changes", ("Undo", "Redo", "Apply", "Copy", "Revert", "Save"), "Apply"),
    ("Move", ("Move to", "Move", "Copy to", "Open", "Replace", "Cancel"), "Move"),
    ("New tab", ("Close all", "Refresh", "Add", "Close", "Pin", "Open"), "Close"),
]
STEPS = [
    ("Account", ("Profile", "Privacy", "Notifications", "Storage", "Help", "Sign out"), "Profile"),
    ("Profile", ("Name", "Location", "Edit photo", "Email", "Discard", "Cancel"), "Edit photo"),
    ("Edit photo", ("Remove", "Back", "Cancel", "Capture", "Choose file", "Preview"), "Choose file"),
    ("File picker", ("Cancel", "Open", "Recents", "Desktop", "Documents", "Downloads"), None),
]


def scene(row, seed):
    from PIL import Image, ImageDraw, ImageFont
    title, names, target = row
    labels = list(names)
    random.Random(seed).shuffle(labels)
    size = 640, 384
    img = Image.new("RGB", size, "#edf1f6")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 20)
    draw.text((38, 25), title, fill="#122333", font=font)
    buttons = {}
    for i, name in enumerate(labels):
        x, y = 36 + i % 3 * 194, 95 + i // 3 * 126
        box = (x, y, x + 174, y + 63)
        buttons[name] = box
        draw.rounded_rectangle(box, radius=11, fill="#18549c")
        draw.text((x + 87, y + 31), name, font=font, fill="white", anchor="mm")
    return img, buttons


def score(brain, row, seed, named, instruction):
    img, boxes = scene(row, seed)
    system = ("You operate a desktop. Return only the next action as JSON. Return {\"done\":true} "
              "if the task is finished. Otherwise ")
    if named:
        system += 'return {"press":"exact visible button label"}. Available controls: ' + json.dumps(list(boxes))
    else:
        system += 'return {"click":[x,y]} with integer coordinates from 0 to 1000 relative to the whole image.'
    before = time.monotonic()
    raw = brain.infer(system, instruction, [img], limit=48)
    picked = "invalid"
    try:
        action = json.loads(raw.strip().removeprefix("```json").removesuffix("```"))
        if action == {"done": True}:
            picked = None
        elif named and set(action) == {"press"} and action["press"] in boxes:
            picked = action["press"]
        elif not named and set(action) == {"click"}:
            x, y = [n * d / 1000. for n, d in zip(action["click"], img.size, strict=True)]
            picked = next((k for k, (l,t,r,b) in boxes.items() if l <= x <= r and t <= y <= b), "miss")
    except (TypeError, KeyError, ValueError):
        pass
    return dict(goal=row[2], screen=row[0], seed=seed, named=named, response=raw, picked=picked,
                correct=picked == row[2], seconds=round(time.monotonic() - before, 2))


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--layouts", type=int, default=2)
    config = args.parse_args()
    model = Omni()
    print(json.dumps({"model": MODEL, "revision": REVISION}))
    for named in [False, True]:
        for i in range(config.layouts):
            for row in PAGES:
                print(json.dumps(score(model, row, 82+i, named, "Click the " + row[2] + " button.")), flush=True)
        # Also score each expected state independently so an early miss doesn't
        # prevent evaluating a later screen. A path succeeds only if all pass.
        for i,row in enumerate(STEPS):
            prompt = "Open Profile, then Edit photo, then Choose file. Stop at File picker."
            result = score(model, row, 104+i, named, prompt)
            print(json.dumps(dict(result, step=i)), flush=True)
