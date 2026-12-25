from odoo import api, fields, models

from .linkpey_api import LinkPeyClient, LinkPeyError, normalize_platform


class LinkpeyChannel(models.Model):
    """A messenger channel of the LinkPey account that is enabled for the public API.

    The list is a copy of GET /api/public/channels/, refreshed from the settings.
    """

    _name = "linkpey.channel"
    _description = "LinkPey channel"
    _order = "platform, name, id"

    name = fields.Char("Channel", required=True)
    key = fields.Char("Key", required=True, index=True, readonly=True, help="platform:chat_id")
    platform = fields.Char("Platform", required=True, readonly=True)
    platform_display_name = fields.Char("Messenger", readonly=True)
    entity_id = fields.Char("Chat ID", required=True, readonly=True)
    username = fields.Char("Username", readonly=True)
    member_count = fields.Integer("Members", readonly=True)
    active = fields.Boolean("Active", default=True,
                            help="Archived: no longer enabled for the API in LinkPey (or removed).")

    @api.depends("name", "platform_display_name", "platform", "username")
    def _compute_display_name(self):
        for channel in self:
            name = "%s — %s" % (channel.platform_display_name or channel.platform, channel.name)
            if channel.username:
                name += " (@%s)" % channel.username.lstrip("@")
            channel.display_name = name

    @api.model
    def sync_from_api(self, client=None):
        """Refresh the channels from LinkPey. Returns the number of active channels."""
        client = client or LinkPeyClient.from_env(self.env)
        items = client.get_channels()

        existing = {c.key: c for c in self.sudo().with_context(active_test=False).search([])}
        seen = set()
        for item in items:
            platform = normalize_platform(item.get("platform"))
            entity_id = str(item.get("entity_id") or "").strip()
            if not platform or not entity_id:
                continue
            key = "%s:%s" % (platform, entity_id)
            seen.add(key)
            vals = {
                "name": item.get("title") or item.get("username") or entity_id,
                "platform": platform,
                "platform_display_name": item.get("platform_display_name") or platform,
                "entity_id": entity_id,
                "username": item.get("username") or False,
                "member_count": int(item.get("member_count") or 0),
                "active": True,
            }
            if key in existing:
                existing[key].write(vals)
            else:
                self.sudo().create(dict(vals, key=key))

        missing = [c for k, c in existing.items() if k not in seen and c.active]
        for channel in missing:
            channel.active = False
        return len(seen)

    @api.model
    def action_sync(self):
        try:
            count = self.sync_from_api()
        except LinkPeyError as err:
            return self._notify(err.message, "danger")
        return self._notify(self.env._("%s channel(s) enabled for the LinkPey API.", count), "success",
                            reload=True)

    @api.model
    def _notify(self, message, kind, reload=False):
        action = {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": "LinkPey", "message": message, "type": kind, "sticky": kind == "danger"},
        }
        if reload:
            action["params"]["next"] = {"type": "ir.actions.client", "tag": "soft_reload"}
        return action
