"""Re-run exported ComfyUI workflows and compare the result with the studio's file.

    python tools/verify_comfy_export.py export.zip [shots/S01_SH01/frame_c004 ...] [--host 127.0.0.1:8188]

Uploads the export's comfyui/input files, queues each item's steps in order (feeding nothing by hand: later steps
read the earlier outputs by their hash names, which the export already contains), and reports whether the last
step's image is identical to result.png (max pixel difference). Videos are compared frame by frame with ffmpeg.
"""
import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from studio import comfy  # noqa: E402


def compare_images(a: bytes, b: bytes) -> dict:
    from PIL import Image, ImageChops
    ia, ib = Image.open(io.BytesIO(a)).convert("RGB"), Image.open(io.BytesIO(b)).convert("RGB")
    if ia.size != ib.size:
        return {"identical": False, "why": f"size {ia.size} vs {ib.size}"}
    diff = ImageChops.difference(ia, ib)
    extrema = max(hi for _lo, hi in diff.getextrema())
    return {"identical": extrema == 0, "max_pixel_diff": extrema}


def compare_videos(a: str, b: str) -> dict:
    def frames_md5(p):
        out = subprocess.run(["ffmpeg", "-v", "error", "-i", p, "-an", "-f", "framemd5", "-"],
                             capture_output=True, text=True).stdout
        return [ln.rsplit(",", 1)[-1].strip() for ln in out.splitlines() if ln and not ln.startswith("#")]
    fa, fb = frames_md5(a), frames_md5(b)
    same = sum(x == y for x, y in zip(fa, fb))
    return {"identical": fa == fb and bool(fa), "frames": [len(fa), len(fb)], "equal_frames": same}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zip")
    ap.add_argument("items", nargs="*")
    ap.add_argument("--host", default="127.0.0.1:8188")
    args = ap.parse_args()
    z = zipfile.ZipFile(args.zip)
    root = z.namelist()[0].split("/")[0]
    manifest = json.loads(z.read(f"{root}/manifest.json"))
    c = comfy.Comfy(args.host)
    with tempfile.TemporaryDirectory() as tmp:
        for name in z.namelist():
            if name.startswith(f"{root}/comfyui/input/") and not name.endswith("/"):
                p = os.path.join(tmp, os.path.basename(name))
                with open(p, "wb") as f:
                    f.write(z.read(name))
                c.upload(p, os.path.basename(name))
        for item in manifest["items"]:
            if args.items and item["folder"] not in args.items:
                continue
            if not item["steps"]:
                continue
            res = None
            for st in item["steps"]:
                res = c.run(json.loads(z.read(f"{root}/{st['api']}")))
            result_name = next(n for n in z.namelist() if n.startswith(f"{root}/{item['folder']}/result."))
            mine = z.read(result_name)
            if res["images"]:
                got = os.path.join(tmp, "got.png")
                k = item.get("batch_index") or 0       # a batch of 4 candidates: this item is image k
                c.download(sorted(res["images"], key=lambda x: x["filename"])[min(k, len(res["images"]) - 1)], got)
                verdict = compare_images(open(got, "rb").read(), mine)
            elif res["videos"]:
                got, ref = os.path.join(tmp, "got.mp4"), os.path.join(tmp, "ref.mp4")
                c.download(res["videos"][0], got)
                with open(ref, "wb") as f:
                    f.write(mine)
                verdict = compare_videos(got, ref)
            else:
                verdict = {"identical": False, "why": "no output"}
            print(json.dumps({"item": item["folder"], "status": item["status"], **verdict,
                              "seconds": round(res["seconds"], 1)}))


if __name__ == "__main__":
    main()
