import logging

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.safe_eval import datetime as safe_datetime
from odoo.tools.safe_eval import safe_eval

from ..tools import template as tpl
from . import message_builder

_logger = logging.getLogger(__name__)


class LinkpeyRule(models.Model):
    """Send published website content of one type (shop products, blog posts, events, ...)
    to LinkPey channels with a message template. Set once, used on every publish."""

    _name = "linkpey.rule"
    _description = "LinkPey publishing rule"
    _order = "sequence, id"

    name = fields.Char("Name", required=True)
    active = fields.Boolean("Active", default=True)
    sequence = fields.Integer("Sequence", default=10)
    res_model = fields.Selection(selection="_selection_res_model", string="Content type", required=True,
                                 help="Website content that has a Publish button.")
    auto_send = fields.Boolean("Send automatically when published", default=True)
    channel_ids = fields.Many2many("linkpey.channel", string="Channels", domain=[("active", "=", True)])
    template = fields.Text("Message template", required=True,
                           default=lambda self: tpl.default_template(self.env.context.get("default_res_model")))
    send_images = fields.Boolean("Send images", default=True)
    max_images = fields.Integer("Max. images", default=10,
                                help="1 = main image only. More than 1 = album (shorter caption: 1000 characters).")
    filter_domain = fields.Char("Only records matching", default="[]",
                                help="Optional filter, e.g. only some product categories.")
    action_id = fields.Many2one("ir.actions.server", "Contextual action", readonly=True, copy=False)
    job_ids = fields.One2many("linkpey.job", "rule_id", string="Sends")
    job_count = fields.Integer("Number of sends", compute="_compute_job_count")
    failed_count = fields.Integer("Failed sends", compute="_compute_job_count")
    placeholders_help = fields.Text("Placeholders", compute="_compute_placeholders_help")

    @api.model
    def _selection_res_model(self):
        names = []
        for name in self.env.registry:
            model = self.env.registry[name]
            if model._abstract or model._transient:
                continue
            published = model._fields.get("is_published")
            # inherited (_inherits): users and product variants are published through their parent
            if not published or published.inherited or "website_url" not in model._fields:
                continue
            # no page of its own on the website (snippet filters, checkout steps, tags, ...)
            compute = getattr(model, "_compute_website_url", None)
            if compute and compute.__qualname__.startswith("WebsitePublishedMixin."):
                continue
            names.append(name)
        # ir.model names are translated in the user's language
        labels = {m.model: m.name for m in self.env["ir.model"].sudo().search([("model", "in", names)])}
        return sorted(((n, labels.get(n) or self.env[n]._description or n) for n in names), key=lambda item: item[1])

    @api.depends("job_ids.state")
    def _compute_job_count(self):
        for rule in self:
            rule.job_count = len(rule.job_ids)
            rule.failed_count = len(rule.job_ids.filtered(lambda j: j.state == "failed"))

    def _compute_placeholders_help(self):
        text = "\n".join("{%s}  %s" % (key, self.env._(label)) for key, label in tpl.PLACEHOLDERS.items())
        for rule in self:
            rule.placeholders_help = text

    @api.onchange("res_model")
    def _onchange_res_model(self):
        defaults = {tpl.default_template(m) for m in ("product.template", "")}
        if self.res_model and (not self.template or self.template in defaults):
            self.template = tpl.default_template(self.res_model)
        if self.res_model and not self.name:
            self.name = dict(self._selection_res_model()).get(self.res_model)

    @api.constrains("max_images")
    def _check_max_images(self):
        for rule in self:
            if not 1 <= rule.max_images <= tpl.MAX_ALBUM_ITEMS:
                raise UserError(self.env._("Max. images must be between 1 and %s.", tpl.MAX_ALBUM_ITEMS))

    @api.constrains("filter_domain", "res_model")
    def _check_filter_domain(self):
        for rule in self:
            try:
                self.env[rule.res_model].sudo().search(rule._get_filter_domain(), limit=1)
            except Exception as err:  # noqa: BLE001
                raise ValidationError(self.env._("The filter of the rule is not valid: %s", err)) from err

    # ------------------------------------------------------------------ matching

    def _get_filter_domain(self):
        self.ensure_one()
        return safe_eval(self.filter_domain or "[]", {
            "uid": self.env.uid,
            "datetime": safe_datetime,
            "context_today": lambda: fields.Date.context_today(self),
        })

    def _filter_records(self, records):
        self.ensure_one()
        domain = self._get_filter_domain()
        return records.filtered_domain(domain) if domain else records

    @api.model
    def _rules_for(self, records, auto=True):
        domain = [("res_model", "=", records._name)]
        if auto:
            domain.append(("auto_send", "=", True))
        return self.sudo().search(domain).filtered("channel_ids")

    # ------------------------------------------------------------------ sending

    @api.model
    def _on_published(self, records):
        """Called when website content becomes published (create or write)."""
        for rule in self._rules_for(records):
            try:
                with self.env.cr.savepoint():
                    jobs = rule._enqueue(records)
            except Exception:  # noqa: BLE001 - a broken rule must never block publishing
                _logger.exception("LinkPey: rule %s could not be applied", rule.id)
                continue
            jobs._schedule_now()

    def _enqueue(self, records, manual=False):
        """Create the send jobs (one per record and channel). Automatic sends happen once per
        record and rule: publishing again after unpublishing does not send it again."""
        Job = self.env["linkpey.job"].sudo()
        jobs = Job.browse()
        for rule in self.sudo():
            targets = rule._filter_records(records.sudo())
            if not manual and targets:
                done = Job.with_context(active_test=False).search([
                    ("rule_id", "=", rule.id),
                    ("res_model", "=", targets._name),
                    ("res_id", "in", targets.ids),
                    ("manual", "=", False),
                ])
                targets = targets.filtered(lambda r, done_ids=set(done.mapped("res_id")): r.id not in done_ids)
            vals = [
                {
                    "rule_id": rule.id,
                    "channel_id": channel.id,
                    "res_model": record._name,
                    "res_id": record.id,
                    "record_name": record.display_name,
                    "manual": manual,
                }
                for record in targets
                for channel in rule.channel_ids
            ]
            if vals:
                jobs |= Job.create(vals)
        return jobs

    def action_send_records(self, records):
        """Manual send (Action menu of the records, see action_create_contextual_action)."""
        self.ensure_one()
        # editors may send the records they can edit; the rules themselves are for administrators
        records.check_access("write")
        self = self.sudo()
        if not self.channel_ids:
            raise UserError(self.env._("Choose at least one channel in the LinkPey rule \"%s\".", self.name))
        jobs = self._enqueue(records, manual=True)
        jobs._schedule_now(limit=len(records))
        return self.env["linkpey.channel"]._notify(
            self.env._("%(count)s message(s) are being sent to LinkPey.", count=len(jobs)), "info")

    def action_create_contextual_action(self):
        """Add "Send to LinkPey" to the Action menu of this content type (list and form)."""
        for rule in self:
            if rule.action_id:
                continue
            model_id = self.env["ir.model"]._get_id(rule.res_model)
            rule.action_id = self.env["ir.actions.server"].sudo().create({
                "name": self.env._("Send to LinkPey (%s)", rule.name),
                "model_id": model_id,
                "binding_model_id": model_id,
                "binding_view_types": "list,form",
                "state": "code",
                "code": "action = env['linkpey.rule'].browse(%d).action_send_records(records)" % rule.id,
            })
        return True

    def action_remove_contextual_action(self):
        self.mapped("action_id").sudo().unlink()
        return True

    def unlink(self):
        self.mapped("action_id").sudo().unlink()
        return super().unlink()

    def action_preview(self):
        """Message of the most recent published record of this type, without sending it."""
        self.ensure_one()
        record = self.env[self.res_model].search([("is_published", "=", True)], order="id desc", limit=1)
        if not record:
            raise UserError(self.env._("There is no published record of this type yet."))
        message, media = message_builder.build(record, self.template, self.send_images, self.max_images)
        raise UserError(self.env._("Preview for \"%(name)s\" (%(images)s image(s)):\n\n%(message)s",
                                   name=record.display_name, images=len(media), message=message))

    def action_view_jobs(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("LinkPey sends"),
            "res_model": "linkpey.job",
            "view_mode": "list,form",
            "domain": [("rule_id", "=", self.id)],
        }
