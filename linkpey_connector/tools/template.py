"""Message template helpers (no Odoo import, so they can be tested on their own).

A template is plain text with placeholders such as {name}, {description}, {link}, {price}.
A line whose placeholders are all empty is dropped, so "💰 {price}" disappears for a record
without a price. The text is fitted to what LinkPey keeps by shortening the long fields
(content, then description), never the link.
"""
import re

PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")

# LinkPey API (adminyar/services/api_channel_send.py): text 4000, caption of one photo 1500,
# caption of an album 1000 characters.
MAX_TEXT = 4000
MAX_CAPTION_SINGLE = 1500
MAX_CAPTION_ALBUM = 1000
MAX_ALBUM_ITEMS = 10

SHRINKABLE = ("content", "description")

PLACEHOLDERS = {
    "name": "Name / title",
    "description": "Short description",
    "content": "Full text",
    "link": "Link on the website",
    "price": "Price with currency (products)",
    "sku": "Internal reference (products)",
    "categories": "Categories",
    "tags": "Tags",
    "hashtags": "Tags as #hashtags",
    "website": "Website / company name",
}


def max_length(image_count):
    if image_count >= 2:
        return MAX_CAPTION_ALBUM
    if image_count == 1:
        return MAX_CAPTION_SINGLE
    return MAX_TEXT


def fill(template, values):
    out = []
    for line in (template or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        keys = PLACEHOLDER_RE.findall(line)
        if not keys:
            out.append(line)
            continue
        # an unknown {word} is plain text and keeps the line
        if not any(k not in values or values[k] for k in keys):
            continue
        out.append(PLACEHOLDER_RE.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), line))
    text = "\n".join(out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def render(template, values, image_count=0):
    values = {k: ("" if v is None else str(v)) for k, v in values.items()}
    limit = max_length(image_count)
    text = fill(template, values)
    if len(text) <= limit:
        return text
    for key in SHRINKABLE:
        if not values.get(key):
            continue
        without = dict(values, **{key: ""})
        room = limit - len(fill(template, without)) - 2
        values[key] = (values[key][: room - 1].rstrip() + "…") if room > 20 else ""
        text = fill(template, values)
        if len(text) <= limit:
            return text
    return text[:limit]


def to_hashtag(name):
    tag = re.sub(r"[^\w]+", "_", (name or "").strip(), flags=re.UNICODE).strip("_")
    return "#" + tag if tag else ""


def hashtags(names):
    return " ".join(t for t in (to_hashtag(n) for n in names) if t)


def default_template(res_model):
    if res_model == "product.template":
        return "🛍 {name}\n\n{description}\n\n💰 {price}\n\n🛒 {link}\n\n{hashtags}"
    return "{name}\n\n{description}\n\n🔗 {link}\n\n{hashtags}"
