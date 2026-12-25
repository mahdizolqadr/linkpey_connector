from odoo import api, fields, models
from odoo.exceptions import UserError

from ..tools import template as tpl
from .linkpey_api import DEFAULT_API_BASE, LinkPeyClient, LinkPeyError

# Content types that can be set up directly in the settings: field prefix -> model (when installed).
# Each one is stored in the first publishing rule of the model; the other types, the filters, ...
# are in the "Advanced rules".
CONTENT_TYPES = {
    "linkpey_blog": "blog.post",
    "linkpey_product": "product.template",
    "linkpey_event": "event.event",
}


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    linkpey_api_token = fields.Char("LinkPey API token", config_parameter="linkpey.api_token",
                                    help="LinkPey panel → Developer section.")
    linkpey_api_base_url = fields.Char("LinkPey API address", config_parameter="linkpey.api_base_url",
                                       default=DEFAULT_API_BASE)
    linkpey_error = fields.Char("LinkPey connection error", config_parameter="linkpey.last_error", readonly=True)
    linkpey_channel_count = fields.Integer("LinkPey channels", compute="_compute_linkpey_channels")
    linkpey_channel_names = fields.Text("Names of the LinkPey channels", compute="_compute_linkpey_channels")

    linkpey_blog_available = fields.Boolean(compute="_compute_linkpey_available")
    linkpey_blog_enabled = fields.Boolean("Send blog posts")
    linkpey_blog_channel_ids = fields.Many2many(
        "linkpey.channel", "linkpey_settings_blog_channel_rel", string="Channels of the blog posts")
    linkpey_blog_template = fields.Text("Message of the blog posts")
    linkpey_blog_images = fields.Boolean("Send the images of the blog posts")

    linkpey_product_available = fields.Boolean(compute="_compute_linkpey_available")
    linkpey_product_enabled = fields.Boolean("Send products")
    linkpey_product_channel_ids = fields.Many2many(
        "linkpey.channel", "linkpey_settings_product_channel_rel", string="Channels of the products")
    linkpey_product_template = fields.Text("Message of the products")
    linkpey_product_images = fields.Boolean("Send the images of the products")

    linkpey_event_available = fields.Boolean(compute="_compute_linkpey_available")
    linkpey_event_enabled = fields.Boolean("Send events")
    linkpey_event_channel_ids = fields.Many2many(
        "linkpey.channel", "linkpey_settings_event_channel_rel", string="Channels of the events")
    linkpey_event_template = fields.Text("Message of the events")
    linkpey_event_images = fields.Boolean("Send the images of the events")

    # ------------------------------------------------------------------ status

    def _compute_linkpey_channels(self):
        channels = self.env["linkpey.channel"].sudo().search([])
        names = "\n".join(channels.mapped("display_name"))
        for settings in self:
            settings.linkpey_channel_count = len(channels)
            settings.linkpey_channel_names = names

    def _compute_linkpey_available(self):
        types = self._linkpey_content_types()
        for settings in self:
            for prefix in CONTENT_TYPES:
                settings["%s_available" % prefix] = prefix in types

    @api.model
    def _linkpey_content_types(self):
        available = {name for name, _label in self.env["linkpey.rule"]._selection_res_model()}
        return {prefix: model for prefix, model in CONTENT_TYPES.items() if model in available}

    @api.model
    def _linkpey_rule(self, res_model):
        return self.env["linkpey.rule"].sudo().search([("res_model", "=", res_model)], limit=1)

    # ------------------------------------------------------------------ load / save

    @api.model
    def get_values(self):
        res = super().get_values()
        for prefix, res_model in self._linkpey_content_types().items():
            rule = self._linkpey_rule(res_model)
            res.update({
                "%s_enabled" % prefix: bool(rule and rule.auto_send),
                "%s_channel_ids" % prefix: [(6, 0, rule.channel_ids.filtered("active").ids)],
                "%s_template" % prefix: rule.template or tpl.default_template(res_model),
                "%s_images" % prefix: rule.send_images if rule else True,
            })
        return res

    def set_values(self):
        params = self.env["ir.config_parameter"].sudo()
        keys = ("linkpey.api_token", "linkpey.api_base_url")
        before = [params.get_param(key) for key in keys]
        super().set_values()
        if before != [params.get_param(key) for key in keys]:
            # a new token: show its channels right away, without another button to press
            self._linkpey_connect()
        self._linkpey_save_rules()

    def _linkpey_connect(self):
        """Load the channels; the result is shown in the settings. Returns the error, if any."""
        error = False
        if self.env["ir.config_parameter"].sudo().get_param("linkpey.api_token"):
            try:
                self.env["linkpey.channel"].sync_from_api()
            except LinkPeyError as err:
                error = err.message
        self.env["ir.config_parameter"].sudo().set_param("linkpey.last_error", error)
        return error

    def _linkpey_save_rules(self):
        labels = dict(self.env["linkpey.rule"]._selection_res_model())
        for prefix, res_model in self._linkpey_content_types().items():
            rule = self._linkpey_rule(res_model)
            enabled = self["%s_enabled" % prefix]
            if not rule and not enabled:
                continue
            channels = self["%s_channel_ids" % prefix]
            if enabled and not channels:
                raise UserError(self.env._("LinkPey: choose at least one channel for \"%s\".", labels[res_model]))
            vals = {
                "auto_send": enabled,
                "send_images": self["%s_images" % prefix],
                "template": self["%s_template" % prefix] or tpl.default_template(res_model),
            }
            # when switched off the boxes are hidden: keep the channels for the next time
            if enabled:
                vals["channel_ids"] = [(6, 0, channels.ids)]
            if rule:
                changed = {k: v for k, v in vals.items() if k != "channel_ids" and rule[k] != v}
                if enabled and rule.channel_ids != channels:
                    changed["channel_ids"] = vals["channel_ids"]
                if changed:
                    rule.write(changed)
            else:
                self.env["linkpey.rule"].sudo().create(dict(vals, name=labels[res_model], res_model=res_model))

    def _linkpey_tick_all(self, prefix):
        """Switched on: every channel is ticked, untick the ones you do not want."""
        if self["%s_enabled" % prefix] and not self["%s_channel_ids" % prefix]:
            self["%s_channel_ids" % prefix] = self.env["linkpey.channel"].search([])

    @api.onchange("linkpey_blog_enabled")
    def _onchange_linkpey_blog_enabled(self):
        self._linkpey_tick_all("linkpey_blog")

    @api.onchange("linkpey_product_enabled")
    def _onchange_linkpey_product_enabled(self):
        self._linkpey_tick_all("linkpey_product")

    @api.onchange("linkpey_event_enabled")
    def _onchange_linkpey_event_enabled(self):
        self._linkpey_tick_all("linkpey_event")

    def action_linkpey_test(self):
        """Save, test the token and refresh the channels."""
        self.ensure_one()
        self.set_values()
        Channel = self.env["linkpey.channel"]
        if not LinkPeyClient.from_env(self.env).token:
            return Channel._notify(self.env._("The LinkPey API token is not set (Settings → LinkPey)."), "danger")
        error = self._linkpey_connect()
        if error:
            return Channel._notify(error, "danger", reload=True)
        count = Channel.search_count([])
        if not count:
            return Channel._notify(self.env._(
                "Connected, but no channel is enabled for the API. Enable channels in the LinkPey panel "
                "(Developer section)."), "warning", reload=True)
        return Channel._notify(self.env._("Connected: %s channel(s) enabled for the LinkPey API.", count),
                               "success", reload=True)
