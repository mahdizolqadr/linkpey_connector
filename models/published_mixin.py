from odoo import api, models


class WebsitePublishedMixin(models.AbstractModel):
    """Every website content with a Publish button (shop products, blog posts, events, courses,
    jobs, pages, ...) inherits this mixin: detect when a record becomes published."""

    _inherit = "website.published.mixin"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if "is_published" in records._fields:
            records.filtered("is_published")._linkpey_published()
        return records

    def write(self, vals):
        if not ({"is_published", "website_published"} & set(vals)) or "is_published" not in self._fields:
            return super().write(vals)
        unpublished = self.filtered(lambda r: not r.is_published)
        result = super().write(vals)
        unpublished.filtered("is_published")._linkpey_published()
        return result

    def _linkpey_published(self):
        if not self:
            return
        ctx = self.env.context
        # module install / demo data, file import (bulk), or explicitly disabled
        if not self.env.registry.ready or ctx.get("install_mode") or ctx.get("import_file") \
                or ctx.get("linkpey_skip"):
            return
        self.env["linkpey.rule"].sudo()._on_published(self)
