from odoo import fields, models

from .linkpey_api import DEFAULT_API_BASE, LinkPeyClient, LinkPeyError


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    linkpey_api_token = fields.Char("LinkPey API token", config_parameter="linkpey.api_token",
                                    help="LinkPey panel → Developer section.")
    linkpey_api_base_url = fields.Char("LinkPey API address", config_parameter="linkpey.api_base_url",
                                       default=DEFAULT_API_BASE)
    linkpey_channel_count = fields.Integer("LinkPey channels", compute="_compute_linkpey_counts")
    linkpey_rule_count = fields.Integer("LinkPey rules", compute="_compute_linkpey_counts")

    def _compute_linkpey_counts(self):
        channels = self.env["linkpey.channel"].sudo().search_count([])
        rules = self.env["linkpey.rule"].sudo().search_count([])
        for settings in self:
            settings.linkpey_channel_count = channels
            settings.linkpey_rule_count = rules

    def action_linkpey_test(self):
        """Save, test the token and refresh the channels."""
        self.ensure_one()
        self.set_values()
        client = LinkPeyClient(self.linkpey_api_token, self.linkpey_api_base_url, env=self.env)
        Channel = self.env["linkpey.channel"]
        try:
            count = Channel.sync_from_api(client)
        except LinkPeyError as err:
            return Channel._notify(err.message, "danger")
        if not count:
            return Channel._notify(self.env._(
                "Connected, but no channel is enabled for the API. Enable channels in the LinkPey panel "
                "(Developer section)."), "warning", reload=True)
        return Channel._notify(self.env._("Connected: %s channel(s) enabled for the LinkPey API.", count),
                               "success", reload=True)
