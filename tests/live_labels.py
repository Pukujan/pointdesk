"""Verify the same synthetic click targets using the Mac's label resolver. No desktop access."""
import base64
import io
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_eval import PAGES, STEPS, scene

if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "dist/pointdesk-native").resolve()
    results, durations = [], []
    for row, seed in ([(p, seed) for seed in (82, 83) for p in PAGES]
                      + [(p, 104+i) for i, p in enumerate(STEPS[:-1])]):
        img, buttons = scene(row, seed)
        data = io.BytesIO()
        img.save(data, format="JPEG", quality=88)
        before = time.monotonic()
        message = dict(op="locate", label=row[2], width=img.width, height=img.height,
                       jpeg=base64.b64encode(data.getvalue()).decode())
        result = json.loads(subprocess.check_output([binary], timeout=10, input=json.dumps(message).encode()+b"\n"))
        durations.append(time.monotonic()-before)
        x,y = result.get("x",-1),result.get("y",-1)
        l,t,r,b=buttons[row[2]]
        results.append(l <= x <= r and t <= y <= b)
        print(row[2],result,results[-1],round(durations[-1],3))
    print("Target hits",sum(results),"/",len(results),"median seconds",round(median(durations),3))
