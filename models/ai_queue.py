# -*- coding: utf-8 -*-
import logging

from odoo import fields, models
from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)


class AICallcenterQueue(models.Model):
    """Inbound customer messages are queued here instead of being sent to
    the LLM synchronously inside the web request that created them
    (discuss.channel.message_post). A cron drains this queue, and the
    channel hook also triggers the cron immediately so replies still feel
    close to real-time - but the slow external HTTP call to the LLM
    provider never blocks the request that posted the customer's message.
    """

    _name = "ai.callcenter.queue"
    _description = "AI Call Center Incoming Message Queue"
    _order = "create_date asc"

    partner_id = fields.Many2one(
        "res.partner", string="Customer",
        help="Customer who sent the inbound message being processed.",
    )
    channel_id = fields.Many2one(
        "discuss.channel", string="Chat Channel",
        help="Live Chat channel the message came from, if applicable.",
    )
    channel_type = fields.Selection(
        [("livechat", "Live Chat"), ("whatsapp", "WhatsApp"), ("other", "Other")],
        default="other",
        help="Source channel for routing the AI reply back to the customer.",
    )
    body = fields.Text(
        string="Message",
        help="Customer message text waiting to be sent to the LLM.",
    )
    state = fields.Selection(
        [
            ("pending", "Pending"),
            ("processing", "Processing"),
            ("done", "Done"),
            ("failed", "Failed"),
        ],
        default="pending",
        index=True,
        help="Pending → Processing → Done, or Failed after a processing error.",
    )
    error_message = fields.Text(
        string="Error",
        help="Last error message if processing failed.",
    )
    processed_date = fields.Datetime(
        string="Processed On",
        help="When the queue job finished successfully or permanently failed.",
    )
    retry_count = fields.Integer(
        string="Retries", default=0,
        help="Number of times processing was attempted after failures.",
    )
    whatsapp_message_id = fields.Char(
        string="WhatsApp Message ID", index=True,
        help="Meta's wamid for this inbound message, used to detect and skip webhook "
             "retries so the same customer message is never processed twice.",
    )

    def _cron_process_queue(self, batch_size=20, max_retries=1):
        """Drain pending jobs. On failure, immediately hand off to a human — never block chat."""
        jobs = self.search([("state", "=", "pending")], limit=batch_size, order="create_date asc")
        _logger.info(
            "AI Call Center queue: processing %s pending job(s) (batch_size=%s)",
            len(jobs),
            batch_size,
        )
        engine = self.env["ai.callcenter.engine"]
        for job in jobs:
            job.write({"state": "processing"})
            if not odoo_config["test_enable"]:
                self.env.cr.commit()
            try:
                engine.process_incoming_message(
                    job.partner_id, job.channel_id, job.channel_type, job.body, queue=job
                )
                job.write({
                    "state": "done",
                    "processed_date": fields.Datetime.now(),
                    "error_message": False,
                })
            except Exception as exc:  # noqa: BLE001
                _logger.exception("AI Call Center: failed to process queue job %s", job.id)
                retries = job.retry_count + 1
                if retries < max_retries:
                    job.write({
                        "state": "pending",
                        "error_message": str(exc),
                        "retry_count": retries,
                    })
                else:
                    engine._fail_queue_job_with_handoff(job, str(exc))
                    job.write({
                        "state": "failed",
                        "processed_date": fields.Datetime.now(),
                        "error_message": str(exc),
                        "retry_count": retries,
                    })
            finally:
                if job.channel_id and job.channel_type == "livechat":
                    engine._set_livechat_typing(job.channel_id, False)
                if not odoo_config["test_enable"]:
                    self.env.cr.commit()

    def action_retry(self):
        self.write({"state": "pending", "error_message": False})
        cron = self.env.ref("pways_ai_callcenter.ir_cron_ai_process_queue", raise_if_not_found=False)
        if cron:
            cron._trigger()

from .log_utils import apply_method_logging

apply_method_logging(AICallcenterQueue)
