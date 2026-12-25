"""Values of a record for the message template, and its images, for any website content."""
import base64
import json
import re

from odoo import fields
from odoo.tools import html2plaintext
from odoo.tools.mimetypes import guess_mimetype

from ..tools import template as tpl

ALLOWED_MIMETYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # LinkPey API limit per image

# First non-empty field wins (depends on the installed apps: shop, blog, events, ...).
DESCRIPTION_FIELDS = ("description_sale", "subtitle", "teaser", "website_meta_description",
                      "description_ecommerce", "description")
CONTENT_FIELDS = ("content", "description_ecommerce", "website_description", "description")
CATEGORY_FIELDS = ("public_categ_ids", "categ_id", "blog_id", "event_type_id", "channel_type")
TAG_FIELDS = ("product_tag_ids", "tag_ids")
IMAGE_FIELDS = ("image_1024", "image_1920")
EXTRA_IMAGE_FIELDS = ("product_template_image_ids",)
HTML_IMAGE_FIELDS = ("content",)  # images inside the text (blog posts)
IMAGE_URL_RE = re.compile(r"/web/image/(\d+)")
IMG_SRC_RE = re.compile(r"<img\b[^>]*?\bsrc=[\"']([^\"']+)[\"']", re.IGNORECASE)


def _text(record, field_name):
    field = record._fields.get(field_name)
    if not field:
        return ""
    value = record[field_name]
    if not value:
        return ""
    if field.type == "html":
        return html2plaintext(value).strip()
    if field.type in ("char", "text"):
        return str(value).strip()
    return ""


def _first_text(record, names):
    for name in names:
        value = _text(record, name)
        if value:
            return value
    return ""


def _names(record, field_name):
    field = record._fields.get(field_name)
    if not field or field.type not in ("many2one", "many2many", "one2many") or not record[field_name]:
        if field and field.type == "selection" and record[field_name]:
            return [dict(field._description_selection(record.env)).get(record[field_name], record[field_name])]
        return []
    return [r.display_name for r in record[field_name] if r.display_name]


def _website(record):
    website = record.website_id if "website_id" in record._fields else None
    return website or record.env["website"].search([], limit=1)


def in_website_language(record):
    """Messages are built without a user (after the commit, or by the cron): use the default
    language of the website, not English."""
    lang = _website(record).default_lang_id.code
    return record.with_context(lang=lang) if lang else record


def future_publish_date(record):
    """Publishing date of planned content (blog posts), or False when it is already visible."""
    date = record.post_date if "post_date" in record._fields else False
    return date if date and date > fields.Datetime.now() else False


def absolute_url(record):
    if "website_url" not in record._fields or record.website_url in (False, "", "#"):
        return ""
    url = record.website_url
    if url.startswith(("http://", "https://")):
        return url
    return record.get_base_url().rstrip("/") + "/" + url.lstrip("/")


def format_price(record):
    if "list_price" not in record._fields:
        return ""
    price = record.list_price
    if not price:
        return ""
    currency = record.currency_id if "currency_id" in record._fields else record.env.company.currency_id
    try:
        from odoo.tools.misc import formatLang
        return formatLang(record.env, price, currency_obj=currency)
    except Exception:  # noqa: BLE001 - formatting must never block a send
        return "%s %s" % (price, currency.symbol or currency.name or "")


def record_values(record):
    tags = []
    for name in TAG_FIELDS:
        tags += _names(record, name)
    categories = []
    for name in CATEGORY_FIELDS:
        categories = _names(record, name)
        if categories:
            break

    website = ""
    if "website_id" in record._fields and record.website_id:
        website = record.website_id.name
    website = website or record.env.company.name

    return {
        "name": record.display_name or "",
        "description": _first_text(record, DESCRIPTION_FIELDS),
        "content": _first_text(record, CONTENT_FIELDS),
        "link": absolute_url(record),
        "price": format_price(record),
        "sku": (record.default_code or "") if "default_code" in record._fields else "",
        "categories": "، ".join(categories),
        "tags": "، ".join(tags),
        "hashtags": tpl.hashtags(tags),
        "website": website or "",
    }


def _media_file(b64_value):
    if not b64_value:
        return None
    data = b64_value if isinstance(b64_value, bytes) else b64_value.encode()
    if len(data) * 3 // 4 > MAX_IMAGE_BYTES:
        return None
    try:
        head = base64.b64decode(data[:64])
    except (ValueError, TypeError):
        return None
    mimetype = guess_mimetype(head)
    if mimetype not in ALLOWED_MIMETYPES:
        return None
    return {"content_type": mimetype, "data": data.decode()}


def _attachment_file(record, url):
    """Image of an attachment URL (/web/image/<id>-...) used by the record. Only what a visitor
    can see: public images, or the images of the record itself."""
    match = IMAGE_URL_RE.search(url or "")
    if match:
        attachment = record.env["ir.attachment"].sudo().browse(int(match.group(1))).exists()
    elif (url or "").startswith("/"):
        attachment = record.env["ir.attachment"].sudo().search(
            [("url", "=", url.split("?")[0]), ("type", "=", "binary")], limit=1)
    else:
        return None
    own = attachment.res_model == record._name and attachment.res_id == record.id
    if not attachment or not (attachment.public or own):
        return None
    return _media_file(attachment.datas)


def _page_images(record):
    """URLs of the cover, then of the images in the text (blog posts, events, ...)."""
    urls = []
    if "cover_properties" in record._fields:
        try:
            cover = json.loads(record.cover_properties or "{}").get("background-image") or ""
        except (ValueError, AttributeError):
            cover = ""
        match = re.search(r"url\([\"']?(.*?)[\"']?\)", cover)
        if match:
            urls.append(match.group(1))
    for name in HTML_IMAGE_FIELDS:
        if name in record._fields:
            urls += IMG_SRC_RE.findall(str(record[name] or ""))
    return list(dict.fromkeys(urls))


def collect_images(record, max_images=tpl.MAX_ALBUM_ITEMS):
    files = []
    max_images = max(0, min(int(max_images or 0), tpl.MAX_ALBUM_ITEMS))

    def add(holder):
        for name in IMAGE_FIELDS:
            if name in holder._fields and holder[name]:
                item = _media_file(holder[name])
                if item:
                    files.append(item)
                return

    add(record)
    for name in EXTRA_IMAGE_FIELDS:  # e.g. the extra product images of the shop
        if name in record._fields:
            for image in record[name]:
                if len(files) >= max_images:
                    break
                add(image)
    for url in _page_images(record):
        if len(files) >= max_images:
            break
        item = _attachment_file(record, url)
        if item and item not in files:
            files.append(item)
    return files[:max_images]


def build(record, template, send_images=True, max_images=tpl.MAX_ALBUM_ITEMS):
    """(message, media_files) for a record."""
    record = in_website_language(record)
    media = collect_images(record, max_images) if send_images else []
    message = tpl.render(template, record_values(record), len(media))
    if not message.strip():
        message = record.display_name or "-"  # the API refuses an empty message
    return message, media
