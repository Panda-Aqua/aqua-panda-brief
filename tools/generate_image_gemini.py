"""Generate an issue's infographics with Nano Banana on the Gemini API. PAID with --run.

Usage: python tools/generate_image_gemini.py <issue_dir> [--only ID] [--force] [--run]

Reads each section's image {id, prompt, aspect_ratio} from content.json, sends it
with the logo as the character reference, and writes images/<id>.png.
Progress lives in images/tasks.json. Without --run it only prints the plan.
"""
import argparse
import base64
import io
from pathlib import Path

import requests
from PIL import Image

from common import ROOT, ToolError, load_brand, read_json, require_env, run_cli, write_json
from render_newsletter import validate

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"  # as in Google's REST examples, December 2026
MAX_IMAGES = 3
# gemini-nano-banana-3, standard tier, from Google's pricing page, December 2026
USD_PER_IMAGE = {"1K": 0.0336, "2K": 0.0504, "4K": 0.113}
# Thinking (about 1,300 tokens at $7.50/M) and input (about 1,350 at $1.50/M),
# seen on the first live run, December 2026
USD_OVERHEAD_PER_IMAGE = 0.012


def logo_png_base64(brand):
    with Image.open(ROOT / brand["logo"]) as image:
        image = image.convert("RGB").resize((1024, 1024), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def build_request(image, brand, logo_b64, model, resolution):
    prompt = (f"{image['prompt'].strip()}\n\nThe red panda in the reference image is the "
              f"brand mascot.\n{brand['infographic_style']}")
    return {
        "model": model,
        "input": [{"type": "text", "text": prompt},
                  {"type": "image", "mime_type": "image/png", "data": logo_b64}],
        "response_format": {"type": "image", "mime_type": "image/png",
                            "aspect_ratio": image.get("aspect_ratio", "4:3"),
                            "image_size": resolution},
    }


def final_image(data):
    """Return the last image the model output, skipping its draft 'thought' images."""
    images, texts = [], []
    for step in data.get("steps") or []:
        if step.get("type") != "model_output":
            continue
        for part in step.get("content") or []:
            if part.get("type") == "image" and part.get("data"):
                images.append(part["data"])
            elif part.get("type") == "text" and part.get("text"):
                texts.append(part["text"])
    if not images:
        said = " ".join(texts)[:300] or "no explanation"
        raise ToolError(f"Gemini returned no image (status: {data.get('status')}). "
                        f"It said: {said}")
    try:
        image = Image.open(io.BytesIO(base64.b64decode(images[-1])))
        image.load()
    except (ValueError, OSError) as e:
        raise ToolError(f"Gemini's image could not be read: {e}") from e
    return image


def describe_error(r):
    try:
        error = r.json().get("error") or {}
    except ValueError:
        error = {}
    message = error.get("message") or r.text[:300]
    hint = ""
    if r.status_code == 429:
        hint = " Rate limit or spend limit reached; wait and try again."
    elif r.status_code in (401, 403):
        hint = " Check GEMINI_API_KEY, and that billing is set up in AI Studio."
    return f"Gemini error {r.status_code} {error.get('status', '')}: {message}.{hint}"


def pick_jobs(issue_dir, only, force):
    content = read_json(issue_dir / "content.json")
    validate(content)
    images = [s["image"] for s in content["sections"] if s.get("image")]
    if len(images) > MAX_IMAGES:
        raise ToolError(f"{len(images)} infographics requested; the limit is {MAX_IMAGES}")
    if only:
        images = [i for i in images if i["id"] == only]
        if not images:
            raise ToolError(f"No image with id '{only}' in content.json")
    tasks_file = issue_dir / "images" / "tasks.json"
    tasks = read_json(tasks_file) if tasks_file.exists() else {}
    jobs = []
    for image in images:
        if not image.get("prompt", "").strip():
            raise ToolError(f"Image '{image['id']}' needs a prompt")
        if force:
            jobs.append(image)
        elif tasks.get(image["id"], {}).get("state") == "ordering":
            raise ToolError(f"The request for '{image['id']}' was interrupted and may have been "
                            "charged. Check usage in AI Studio, then use --only with --force.")
        elif not (issue_dir / "images" / f"{image['id']}.png").exists():
            jobs.append(image)
    return jobs, tasks, tasks_file


def generate(issue_dir, only=None, force=False, model="gemini-nano-banana-3", resolution="2K"):
    issue_dir = Path(issue_dir)
    jobs, tasks, tasks_file = pick_jobs(issue_dir, only, force)
    if not jobs:
        return []
    key = require_env("GEMINI_API_KEY")
    brand = load_brand()
    logo_b64 = logo_png_base64(brand)
    headers = {"x-goog-api-key": key, "Api-Revision": API_REVISION}
    done = []
    for image in jobs:
        image_id = image["id"]

        def record(**values):
            tasks[image_id] = values
            write_json(tasks_file, tasks)

        record(state="ordering", model=model, resolution=resolution)
        try:
            # Google recommends allowing at least 300 seconds.
            r = requests.post(URL, headers=headers, timeout=(15, 360),
                              json=build_request(image, brand, logo_b64, model, resolution))
        except requests.RequestException as e:
            raise ToolError(f"Lost contact while making '{image_id}': {e}. It may have been "
                            "charged; check usage in AI Studio before retrying.") from e
        if r.status_code != 200:
            record(state="rejected", error=describe_error(r))
            raise ToolError(describe_error(r))
        try:
            data = r.json()
        except ValueError as e:
            raise ToolError("Gemini replied without JSON; the request may have been charged. "
                            "Check usage in AI Studio before retrying.") from e
        try:
            picture = final_image(data)
        except ToolError as e:
            record(state="failed", error=str(e), interaction=data.get("id"))
            raise
        target = issue_dir / "images" / f"{image_id}.png"
        partial = target.with_suffix(".partial")
        picture.save(partial, "PNG")
        partial.replace(target)
        record(state="done", model=model, resolution=resolution,
               interaction=data.get("id"), usage=data.get("usage"))
        done.append(image_id)
        print(f"Saved images/{image_id}.png ({picture.width}x{picture.height})")
    return done


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("issue_dir")
    p.add_argument("--only", help="just this image id")
    p.add_argument("--force", action="store_true", help="pay again for an image (needs --only)")
    p.add_argument("--model", default="gemini-nano-banana-3")
    p.add_argument("--resolution", default="2K", choices=list(USD_PER_IMAGE))
    p.add_argument("--run", action="store_true", help="make the paid calls")
    a = p.parse_args()
    if a.force and not a.only:
        raise ToolError("--force needs --only, so one image is regenerated at a time")
    if a.run:
        if not generate(a.issue_dir, a.only, a.force, a.model, a.resolution):
            print("Nothing to do: every image already exists.")
        return
    jobs, _, _ = pick_jobs(Path(a.issue_dir), a.only, a.force)
    print("DRY RUN, nothing sent.")
    for image in jobs:
        print(f"- {image['id']}: new image")
    if a.model == "gemini-nano-banana-3":
        each = USD_PER_IMAGE[a.resolution] + USD_OVERHEAD_PER_IMAGE
        print(f"Estimated cost: about ${len(jobs) * each:.2f}")
    print("Add --run to make the paid calls.")


if __name__ == "__main__":
    run_cli(main)
