from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from ..models import message_builder
from ..models.linkpey_api import LinkPeyClient, LinkPeyError

API = "odoo.addons.linkpey_connector.models.linkpey_api.LinkPeyClient"


@tagged("post_install", "-at_install")
class TestLinkpey(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("linkpey.api_token", "lp_test")
        cls.channel_tg = cls.env["linkpey.channel"].create({
            "name": "News", "key": "telegram:-1001", "platform": "telegram",
            "platform_display_name": "Telegram", "entity_id": "-1001"})
        cls.channel_eita = cls.env["linkpey.channel"].create({
            "name": "Shop", "key": "eita:555", "platform": "eita",
            "platform_display_name": "Eitaa", "entity_id": "555"})
        # website.page: always there when "website" is installed, and it has a Publish button
        cls.rule = cls.env["linkpey.rule"].create({
            "name": "Pages", "res_model": "website.page",
            "channel_ids": [(6, 0, (cls.channel_tg | cls.channel_eita).ids)],
            "template": "{name}\n\n💰 {price}\n\n🔗 {link}", "send_images": False,
        })

    def _page(self, published=False, name="LinkPey test page"):
        view = self.env["ir.ui.view"].create({
            "name": name, "type": "qweb", "key": "linkpey_connector.test_%s" % self.env["ir.ui.view"].search_count([]),
            "arch": "<t t-name='x'><div/></t>"})
        return self.env["website.page"].create({
            "view_id": view.id, "url": "/linkpey-test-%s" % view.id, "is_published": published,
            "website_id": self.env["website"].search([], limit=1).id})

    def _jobs(self, record):
        return self.env["linkpey.job"].search([("res_model", "=", record._name), ("res_id", "=", record.id)])

    def test_selection_lists_publishable_models(self):
        models = dict(self.env["linkpey.rule"]._selection_res_model())
        self.assertIn("website.page", models)
        self.assertNotIn("res.users", models)

    def test_publish_creates_jobs_once(self):
        page = self._page()
        self.assertFalse(self._jobs(page))
        page.is_published = True
        jobs = self._jobs(page)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(set(jobs.mapped("state")), {"pending"})
        page.is_published = False
        page.is_published = True
        self.assertEqual(len(self._jobs(page)), 2, "published again: no second automatic send")

    def test_create_published_and_publish_button(self):
        page = self._page(published=True)
        self.assertEqual(len(self._jobs(page)), 2)
        other = self._page(name="Other")
        other.website_publish_button()
        self.assertEqual(len(self._jobs(other)), 2)

    def test_skip_install_import_and_context(self):
        for ctx in ({"import_file": True}, {"linkpey_skip": True}, {"install_mode": True}):
            page = self._page().with_context(**ctx)
            page.is_published = True
            self.assertFalse(self._jobs(page), ctx)

    def test_filter_and_auto_send_off(self):
        self.rule.filter_domain = "[('name', 'ilike', 'only this')]"
        page = self._page()
        page.is_published = True
        self.assertFalse(self._jobs(page))
        self.rule.filter_domain = "[]"
        self.rule.auto_send = False
        page2 = self._page(name="p2")
        page2.is_published = True
        self.assertFalse(self._jobs(page2))

    def test_process_sends_and_logs(self):
        page = self._page()
        page.is_published = True
        jobs = self._jobs(page)
        with patch(API + ".send_to_channel", return_value={"message": "queued", "message_id": 7}) as send:
            jobs._process()
        self.assertEqual(send.call_count, 2)
        platform, chat_id, message, media = send.call_args_list[0].args
        self.assertIn(platform, ("telegram", "eita"))
        self.assertIn("LinkPey test page", message)
        self.assertIn("/linkpey-test-", message)
        self.assertNotIn("💰", message, "empty price line dropped")
        self.assertEqual(set(jobs.mapped("state")), {"sent"})

    def test_transport_error_retries_then_fails(self):
        page = self._page()
        page.is_published = True
        jobs = self._jobs(page)
        with patch(API + ".send_to_channel", side_effect=LinkPeyError("down", transport=True)):
            jobs._process()
            self.assertEqual(set(jobs.mapped("state")), {"pending"})
            jobs._process()
            jobs._process()
        self.assertEqual(set(jobs.mapped("state")), {"failed"})
        self.assertEqual(jobs[0].attempts, 3)

    def test_api_refusal_fails_at_once(self):
        page = self._page()
        page.is_published = True
        jobs = self._jobs(page)
        with patch(API + ".send_to_channel", side_effect=LinkPeyError("quota", status=400)):
            jobs._process()
        self.assertEqual(set(jobs.mapped("state")), {"failed"})
        self.assertEqual(jobs[0].error, "quota")

    def test_unpublished_before_send_cancelled(self):
        page = self._page()
        page.is_published = True
        page.with_context(linkpey_skip=True).is_published = False
        jobs = self._jobs(page)
        with patch(API + ".send_to_channel") as send:
            jobs._process()
        send.assert_not_called()
        self.assertEqual(set(jobs.mapped("state")), {"cancelled"})

    def test_manual_send_and_contextual_action(self):
        page = self._page(published=True)
        self.rule.action_create_contextual_action()
        self.assertTrue(self.rule.action_id.binding_model_id)
        self.rule.action_send_records(page)
        self.assertEqual(len(self._jobs(page).filtered("manual")), 2)
        action = self.rule.action_id
        self.rule.unlink()
        self.assertFalse(action.exists())

    def test_manual_send_by_editor(self):
        editor = self.env["res.users"].create({
            "name": "Editor", "login": "linkpey_editor",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id, self.env.ref("website.group_website_designer").id])]})
        page = self._page()
        self.rule.with_user(editor).action_send_records(page.with_user(editor))
        self.assertEqual(len(self._jobs(page)), 2)

    def test_broken_rule_never_blocks_publishing(self):
        with self.assertRaises(ValidationError):
            self.rule.filter_domain = "[('no_such_field', '=', 1)]"
        page = self._page()
        with patch.object(type(self.rule), "_get_filter_domain", side_effect=ValueError("broken")), \
                mute_logger("odoo.addons.linkpey_connector.models.linkpey_rule"):
            page.is_published = True
        self.assertTrue(page.is_published)
        self.assertFalse(self._jobs(page))

    def test_message_in_website_language(self):
        self.env["res.lang"]._activate_lang("fa_IR")
        lang = self.env["res.lang"]._lang_get("fa_IR")
        page = self._page()
        page.website_id.write({"language_ids": [(4, lang.id)], "default_lang_id": lang.id})
        page.is_published = True
        self.assertEqual(message_builder.in_website_language(page).env.lang, "fa_IR")

    def test_planned_content_waits(self):
        page = self._page()
        page.is_published = True
        jobs = self._jobs(page)
        planned = fields.Datetime.now() + timedelta(days=1)
        with patch.object(message_builder, "future_publish_date", return_value=planned), \
                patch(API + ".send_to_channel") as send:
            jobs._process()
            self.env["linkpey.job"]._cron_process_pending()
        send.assert_not_called()
        self.assertEqual(jobs.mapped("state"), ["pending", "pending"])
        self.assertEqual(jobs[0].scheduled_date, planned)

    def test_read_timeout_is_not_retried(self):
        client = LinkPeyClient("lp_test", env=self.env)
        with patch("requests.request", side_effect=requests.exceptions.ReadTimeout()), \
                mute_logger("odoo.addons.linkpey_connector.models.linkpey_api"), \
                self.assertRaises(LinkPeyError) as error:
            client.send_to_channel("telegram", "-1001", "x")
        self.assertFalse(error.exception.transport)

    def test_settings_page(self):
        """Token saved: the channels are loaded. Switched on: a rule is made, and publishing sends."""
        if "blog.post" not in self.env:
            self.skipTest("website_blog is not installed")
        Settings = self.env["res.config.settings"]
        self.env["linkpey.rule"].search([("res_model", "=", "blog.post")]).unlink()
        items = [{"entity_id": "-1001", "platform": "telegram", "title": "News", "username": "news",
                  "platform_display_name": "Telegram"}]
        with patch(API + ".get_channels", return_value=items) as get_channels:
            Settings.create({"linkpey_api_token": "lp_new"}).set_values()
            self.assertEqual(get_channels.call_count, 1)
            settings = Settings.create({})
            self.assertEqual(settings.linkpey_channel_names, "Telegram — News (@news)")
            self.assertFalse(settings.linkpey_blog_enabled)
            settings.linkpey_blog_enabled = True
            with self.assertRaises(UserError):
                settings.set_values()
            settings._onchange_linkpey_blog_enabled()
            settings.set_values()
            self.assertEqual(get_channels.call_count, 1, "same token: not loaded again")
        rule = self.env["linkpey.rule"].search([("res_model", "=", "blog.post")])
        self.assertEqual(rule.channel_ids, self.channel_tg)
        post = self.env["blog.post"].create({"name": "Hello", "blog_id": self.env["blog.blog"].create({"name": "B"}).id})
        post.is_published = True
        self.assertEqual(len(self._jobs(post)), 1)
        settings = Settings.create({})
        self.assertTrue(settings.linkpey_blog_enabled)
        settings.linkpey_blog_enabled = False
        settings.set_values()
        self.assertFalse(rule.auto_send)
        self.assertEqual(rule.channel_ids, self.channel_tg, "kept for the next time")

    def test_settings_connection_error_is_shown(self):
        Settings = self.env["res.config.settings"]
        with patch(API + ".get_channels", side_effect=LinkPeyError("bad token")):
            Settings.create({"linkpey_api_token": "lp_bad"}).set_values()
        self.assertEqual(Settings.create({}).linkpey_error, "bad token")

    def test_blog_images(self):
        if "blog.post" not in self.env:
            self.skipTest("website_blog is not installed")
        def attachment(color, **vals):
            image = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk%sPj/HwAEggH/" % color
            return self.env["ir.attachment"].create(dict({"name": "i.png", "datas": image + "A" * (-len(image) % 4)}, **vals))
        cover, inside, private = attachment("+M", public=True), attachment("+N", public=True), attachment("+O")
        post = self.env["blog.post"].create({
            "name": "Hello", "blog_id": self.env["blog.blog"].create({"name": "B"}).id,
            "cover_properties": '{"background-image": "url(/web/image/%s-a/i.png)"}' % cover.id,
            "content": '<p>x<img src="/web/image/%s-a/i.png"/><img src="/web/image/%s"/></p>' % (inside.id, private.id)})
        images = [item["data"] for item in message_builder.collect_images(post, 10)]
        self.assertEqual(images, [cover.datas.decode(), inside.datas.decode()], "private files are never sent")

    def test_sync_channels(self):
        items = [{"entity_id": "-1001", "platform": "telegram", "title": "News 2", "platform_display_name": "Telegram"},
                 {"entity_id": "9", "platform": "eitaa", "title": "New", "platform_display_name": "Eitaa"}]
        with patch(API + ".get_channels", return_value=items):
            count = self.env["linkpey.channel"].sync_from_api()
        self.assertEqual(count, 2)
        self.assertEqual(self.channel_tg.name, "News 2")
        self.assertFalse(self.channel_eita.active, "no longer enabled for the API: archived")
        self.assertTrue(self.env["linkpey.channel"].search([("key", "=", "eita:9")]))


@tagged("post_install", "-at_install")
class TestLinkpeyPersian(TransactionCase):
    """i18n/fa.po is loaded and its references match (field labels, code messages, views)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fa_IR")
        cls.env["ir.module.module"]._load_module_terms(["linkpey_connector"], ["fa_IR"], overwrite=True)

    def test_field_label(self):
        fields = self.env["linkpey.rule"].with_context(lang="fa_IR").fields_get(["res_model", "send_images"])
        self.assertEqual(fields["res_model"]["string"], "نوع محتوا")
        self.assertEqual(fields["send_images"]["string"], "ارسال تصاویر")

    def test_selection(self):
        state = self.env["linkpey.job"].with_context(lang="fa_IR").fields_get(["state"])["state"]
        self.assertIn(("sent", "ارسال‌شده"), state["selection"])

    def test_code_message(self):
        env = self.env(context=dict(self.env.context, lang="fa_IR"))
        self.assertEqual(env._("Send to LinkPey (%s)", "x"), "ارسال به لینک‌پی (x)")

    def test_view_and_menu(self):
        arch = self.env["linkpey.rule"].with_context(lang="fa_IR").get_view(
            self.env.ref("linkpey_connector.linkpey_rule_view_form").id)["arch"]
        self.assertIn("افزودن به منوی عملیات", arch)
        self.assertEqual(self.env.ref("linkpey_connector.menu_linkpey_root").with_context(lang="fa_IR").name, "لینک‌پی")
