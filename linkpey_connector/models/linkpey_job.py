import logging

from odoo import SUPERUSER_ID, api, fields, models, modules

from . import message_builder
from .linkpey_api import LinkPeyClient, LinkPeyError

_logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
MAX_IMMEDIATE_RECORDS = 5  # records sent right after a save; the rest (bulk publish) by the cron
POSTCOMMIT_KEY = "linkpey_job_ids"


class LinkpeyJob(models.Model):
    """One message of one record to one channel, and its result (the send log)."""

    _name = "linkpey.job"
    _description = "LinkPey send"
    _order = "id desc"
    _rec_name = "record_name"

    rule_id = fields.Many2one("linkpey.rule", "Rule", ondelete="set null", index=True)
    channel_id = fields.Many2one("linkpey.channel", "Channel", required=True, ondelete="cascade", index=True)
    res_model = fields.Char("Model", required=True, index=True)
    res_id = fields.Many2oneReference("Record ID", model_field="res_model", required=True, index=True)
    record_name = fields.Char("Record")
    manual = fields.Boolean("Sent by hand", help="Sent from the Action menu, not automatically on publish.")
    state = fields.Selection([
        ("pending", "Pending"),
        ("sent", "Sent"),
        ("failed", "Failed"),
        ("cancelled", "Cancelled"),
    ], "Status", default="pending", required=True, index=True)
    attempts = fields.Integer("Attempts", readonly=True)
    message = fields.Text("Message", readonly=True)
    images = fields.Integer("Images", readonly=True)
    error = fields.Text("Error", readonly=True)
    result = fields.Char("Answer", readonly=True, help="Answer of LinkPey")
    sent_date = fields.Datetime("Sent on", readonly=True)
    scheduled_date = fields.Datetime("Not before", readonly=True, index=True,
                                     help="Publishing date of the record, when it is in the future.")

    # ------------------------------------------------------------------ scheduling

    def _schedule_now(self, limit=MAX_IMMEDIATE_RECORDS):
        """Send right after the current transaction is committed (the record and its images,
        prices, ... are saved by then), without waiting for the cron."""
        if not self:
            return
        cr = self.env.cr
        pending = cr.postcommit.data.get(POSTCOMMIT_KEY)
        if pending is None:
            pending = cr.postcommit.data[POSTCOMMIT_KEY] = []
            registry = self.env.registry

            @cr.postcommit.add
            def _send_after_commit():
                ids = list(dict.fromkeys(pending))
                try:
                    with registry.cursor() as new_cr:
                        env = api.Environment(new_cr, SUPERUSER_ID, {})
                        env["linkpey.job"].browse(ids).exists()._process(max_records=limit)
                except Exception:  # noqa: BLE001 - the cron sends what is left
                    _logger.exception("LinkPey: immediate send failed, the cron will retry")
        pending.extend(self.ids)

    def _trigger_cron(self):
        cron = self.env.ref("linkpey_connector.ir_cron_linkpey_send", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()

    @api.model
    def _cron_process_pending(self):
        due = [("state", "=", "pending"),
               "|", ("scheduled_date", "=", False), ("scheduled_date", "<=", fields.Datetime.now())]
        jobs = self.search(due, order="id", limit=500)
        jobs._process(max_records=50)
        if self.search_count(due + [("attempts", "=", 0)], limit=1):
            self._trigger_cron()  # more left: run again soon

    # ------------------------------------------------------------------ sending

    def _process(self, max_records=None):
        """Send pending jobs, one record (all its channels) at a time, committing after each
        message so a crash never sends the same message twice."""
        groups = {}
        for job in self.filtered(lambda j: j.state == "pending"):
            groups.setdefault((job.rule_id.id, job.res_model, job.res_id, job.manual), self.browse())
            groups[(job.rule_id.id, job.res_model, job.res_id, job.manual)] |= job

        client = None
        left = False
        for index, jobs in enumerate(groups.values()):
            if max_records is not None and index >= max_records:
                left = True
                break
            client = client or LinkPeyClient.from_env(self.env)
            jobs._send_group(client)

        if left:
            self._trigger_cron()

    def _commit(self):
        if not modules.module.current_test:
            self.env.cr.commit()  # pylint: disable=invalid-commit - own cursor (postcommit / cron)

    def _lock_pending(self):
        """Lock the jobs that are still pending; another worker (cron / second request) may be
        sending the others."""
        self.flush_recordset()
        self.env.cr.execute(
            "SELECT id FROM linkpey_job WHERE id IN %s AND state = 'pending' ORDER BY id FOR UPDATE SKIP LOCKED",
            [tuple(self.ids)],
        )
        locked = self.browse([row[0] for row in self.env.cr.fetchall()])
        locked.invalidate_recordset()
        return locked

    def _close(self, vals):
        """Same result for all the jobs of the record, nothing was sent."""
        self._lock_pending().write(vals)
        self._commit()

    def _send_group(self, client):
        first = self[0]
        rule = first.rule_id
        record = self.env[first.res_model].browse(first.res_id).exists() if first.res_model in self.env else None
        if not record or not rule:
            self._close({"state": "cancelled", "error": self.env._("The record or the rule was deleted.")})
            return
        if not first.manual:
            if not record.is_published:
                self._close({"state": "cancelled", "error": self.env._("Unpublished before it was sent.")})
                return
            publish_date = message_builder.future_publish_date(record)
            if publish_date:  # e.g. a blog post planned for tomorrow: its page is not visible yet
                self._close({"scheduled_date": publish_date})
                return

        try:
            message, media = message_builder.build(record, rule.template, rule.send_images, rule.max_images)
        except Exception as err:  # noqa: BLE001
            _logger.exception("LinkPey: could not build the message of %s", record)
            self._close({"state": "failed", "error": self.env._("Could not build the message: %s", err)})
            return

        for job in self:
            job = job._lock_pending()
            if not job:
                continue
            vals = {"message": message, "images": len(media), "attempts": job.attempts + 1}
            if not job.channel_id.active:
                vals.update(state="failed", error=self.env._("This channel is no longer enabled for the LinkPey API."))
            else:
                try:
                    answer = client.send_to_channel(job.channel_id.platform, job.channel_id.entity_id, message, media)
                except LinkPeyError as err:
                    retry = err.transport and vals["attempts"] < MAX_ATTEMPTS
                    vals.update(state="pending" if retry else "failed", error=err.message)
                else:
                    vals.update(state="sent", error=False, sent_date=fields.Datetime.now(),
                                result=str(answer.get("message") or answer.get("message_id") or "")[:250])
            job.write(vals)
            job._commit()

    def action_retry(self):
        jobs = self.filtered(lambda j: j.state in ("failed", "cancelled"))
        jobs.write({"state": "pending", "attempts": 0, "error": False})
        jobs._schedule_now(limit=len(jobs))
        return True

    def action_open_record(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
        }
