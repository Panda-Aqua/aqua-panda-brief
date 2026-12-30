"""Build the branded email from content.json, research.json and images/.

Usage: python tools/render_newsletter.py <issue_dir>

Writes newsletter.html (cid: images, for sending), preview.html (local images,
for the browser), newsletter.txt, email_images/ and email.json.
The content.json format is documented in workflows/newsletter.md.
"""
import argparse
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup, escape
from PIL import Image

from common import ROOT, ToolError, load_brand, read_json, run_cli, write_json

CITATION = re.compile(r"\[(?:web:)?(\d+)\]")
BOLD = re.compile(r"\*\*(.+?)\*\*")
IMAGE_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
CLIP_WARNING_BYTES = 95_000  # Gmail clips messages at roughly 102 KB of HTML


class Citations:
    """Turns [n] research ids into links numbered in order of first use."""

    def __init__(self, research, link_color, titles=None):
        self.by_id = {str(s["id"]): dict(s) for s in research.get("sources", [])}
        for source_id, title in (titles or {}).items():
            if source_id not in self.by_id:
                raise ToolError(f"source_titles names [{source_id}], which isn't in research.json")
            self.by_id[source_id]["title"] = title
        self.link_color = link_color
        self.order = []

    def number(self, source_id):
        source = self.by_id.get(source_id)
        if source is None:
            raise ToolError(f"Citation [{source_id}] has no matching source in research.json")
        if urlparse(source["url"]).scheme not in ("http", "https"):
            raise ToolError(f"Source [{source_id}] does not have a web URL")
        if source_id not in self.order:
            self.order.append(source_id)
        return self.order.index(source_id) + 1

    def html(self, text):
        def link(match):
            n = self.number(match.group(1))
            url = escape(self.by_id[match.group(1)]["url"])
            return (f'<a href="{url}" style="color:{self.link_color};font-size:12px;'
                    f'text-decoration:underline;">[{n}]</a>')

        escaped = BOLD.sub(r"<strong>\1</strong>", str(escape(text)))
        return Markup(CITATION.sub(link, escaped))

    def plain(self, text):
        return CITATION.sub(lambda m: f"[{self.number(m.group(1))}]", BOLD.sub(r"\1", text))

    def listing(self):
        result = []
        for n, source_id in enumerate(self.order, 1):
            s = self.by_id[source_id]
            result.append({"n": n, "url": s["url"], "title": s.get("title") or s["url"],
                           "domain": urlparse(s["url"]).netloc.removeprefix("www.")})
        return result


def validate(content):
    for key in ("subject", "preview_text", "title", "date", "intro", "sections", "takeaways"):
        if not content.get(key):
            raise ToolError(f"content.json is missing '{key}'")
    for key in ("intro", "sections", "takeaways"):
        if not isinstance(content[key], list):
            raise ToolError(f"content.json '{key}' must be a list")
    seen = set()
    for i, section in enumerate(content["sections"], 1):
        if not section.get("heading") or not isinstance(section.get("paragraphs"), list):
            raise ToolError(f"Section {i} needs a heading and a list of paragraphs")
        image = section.get("image")
        if image:
            image_id = image.get("id", "")
            if not IMAGE_ID.fullmatch(image_id) or image_id in seen or image_id == "logo":
                raise ToolError(f"Section {i} image id must be unique, lowercase letters, "
                                f"digits and hyphens, and not 'logo': {image_id!r}")
            if not image.get("alt", "").strip():
                raise ToolError(f"Image '{image_id}' needs alt text")
            seen.add(image_id)


def save_email_image(source, target, max_width):
    if not source.exists():
        raise ToolError(f"Missing image: {source}")
    with Image.open(source) as image:
        image = image.convert("RGB")
        if image.width > max_width:
            height = round(image.height * max_width / image.width)
            image = image.resize((max_width, height), Image.LANCZOS)
        image.save(target, "JPEG", quality=86, optimize=True)


def plain_text(content, cites, brand, display_date):
    lines = [brand["name"], display_date, "", content["title"], ""]
    for p in content["intro"]:
        lines += [cites.plain(p), ""]
    for i, s in enumerate(content["sections"], 1):
        lines += [f"{i}. {s['heading']}", ""]
        for p in s["paragraphs"]:
            lines += [cites.plain(p), ""]
        if s.get("image"):
            lines += [f"[Infographic: {s['image']['alt']}]", ""]
            if s["image"].get("caption"):
                lines += [cites.plain(s["image"]["caption"]), ""]
    lines += ["KEY TAKEAWAYS"] + [f"- {cites.plain(t)}" for t in content["takeaways"]] + [""]
    if content.get("signoff"):
        lines += [cites.plain(content["signoff"]), ""]
    if cites.order:
        lines += ["SOURCES"] + [f"{s['n']}. {s['title']}: {s['url']}" for s in cites.listing()]
    return "\n".join(lines) + "\n"


def render(issue_dir):
    issue_dir = Path(issue_dir)
    brand = load_brand()
    content = read_json(issue_dir / "content.json")
    research = read_json(issue_dir / "research.json")
    validate(content)
    try:
        d = date.fromisoformat(content["date"])
    except ValueError as e:
        raise ToolError("content.json 'date' must look like 2026-12-31") from e
    display_date = f"{d:%B} {d.day}, {d.year}"

    cites = Citations(research, brand["colors"]["link"], content.get("source_titles"))
    out = issue_dir / "email_images"
    out.mkdir(exist_ok=True)
    save_email_image(ROOT / brand["logo"], out / "logo.jpg", 264)
    images = [{"cid": "logo", "file": "email_images/logo.jpg"}]

    def build(src):
        sections = []
        for s in content["sections"]:
            view = {"heading": s["heading"], "image": None,
                    "paragraphs": [cites.html(p) for p in s["paragraphs"]]}
            if s.get("image"):
                im = s["image"]
                view["image"] = {"src": src(im["id"]), "alt": im["alt"],
                                 "caption": cites.html(im.get("caption", ""))}
            sections.append(view)
        values = {
            "subject": content["subject"], "preview_text": content["preview_text"],
            "title": content["title"], "date": display_date, "name": brand["name"],
            "logo_alt": brand["logo_alt"], "logo_src": src("logo"),
            "c": brand["colors"], "fonts": brand["fonts"],
        }
        # Order matters: citations are numbered as the reader meets them.
        values["intro"] = [cites.html(p) for p in content["intro"]]
        values["sections"] = sections
        values["takeaways"] = [cites.html(t) for t in content["takeaways"]]
        values["signoff"] = cites.html(content.get("signoff", ""))
        values["sources"] = cites.listing()
        env = Environment(loader=FileSystemLoader(ROOT / "tools" / "templates"),
                          autoescape=True, undefined=StrictUndefined)
        return env.get_template("newsletter.html").render(values)

    # Walking the plain text first fixes citation numbers in reading order.
    text = plain_text(content, cites, brand, display_date)
    for s in content["sections"]:
        if s.get("image"):
            image_id = s["image"]["id"]
            save_email_image(issue_dir / "images" / f"{image_id}.png",
                             out / f"{image_id}.jpg", 1072)
            images.append({"cid": image_id, "file": f"email_images/{image_id}.jpg"})

    html = build(lambda i: f"cid:{i}")
    (issue_dir / "newsletter.html").write_text(html, encoding="utf-8")
    (issue_dir / "preview.html").write_text(build(lambda i: f"email_images/{i}.jpg"),
                                            encoding="utf-8")
    (issue_dir / "newsletter.txt").write_text(text, encoding="utf-8")
    write_json(issue_dir / "email.json", {"subject": content["subject"], "images": images})
    return len(html.encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("issue_dir")
    args = parser.parse_args()
    size = render(args.issue_dir)
    print(f"Built {Path(args.issue_dir) / 'preview.html'} ({size / 1024:.1f} KB of HTML)")
    if size > CLIP_WARNING_BYTES:
        print("WARNING: Gmail may clip this email (limit is roughly 102 KB). Shorten it.")


if __name__ == "__main__":
    run_cli(main)
