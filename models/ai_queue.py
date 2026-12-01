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
    company_id = fields.Many2one(
        "res.company", string="Company", default=lambda self: self.env.company,
        help="Company that was active when this message arrived (correctly resolved by "
             "Odoo's normal per-request/website company routing at that moment) — the "
             "async cron reactivates this exact company via with_company() when it "
             "processes the job later, instead of silently using the cron user's own "
             "default company in a multi-company install.",
    )
    is_vip = fields.Boolean(
        related="partner_id.ai_cc_vip", store=True, index=True,
        help="Denormalized from the customer for fast queue-ordering (avoids a join in "
             "the claim query's hot path). VIP jobs are claimed before older non-VIP ones.",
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

    # Real bug, 2026-08-05 audit (M2): the webhook's own dedup check (search_count then
    # create) was check-then-create, not atomic - two concurrent webhook deliveries for
    # the same wamid could both pass the check before either finished creating its job,
    # producing a duplicate reply to the customer. A DB-level constraint closes the race
    # regardless of timing; NULL/blank wamid (every livechat-originated job) is exempt
    # since Postgres UNIQUE allows multiple NULLs. Uses the new declarative
    # models.Constraint style, not _sql_constraints - the old tuple-list syntax is
    # confirmed NOT enforced in this Odoo 19 build (see Odoo-Mistakes.md).
    _whatsapp_message_id_uniq = models.Constraint(
        "UNIQUE(whatsapp_message_id)",
        "This WhatsApp message was already queued.",
    )

    def _claim_pending_jobs(self, batch_size):
        """Atomically claim a batch of pending jobs and flip them to 'processing'.

        Uses SELECT ... FOR UPDATE SKIP LOCKED so two concurrent cron runs (e.g. the
        scheduled cron overlapping with an immediate _trigger() from a fresh inbound
        message) can never both grab the same job — the second run's query simply skips
        any row already locked by the first, instead of racing to double-process it.
        Commits right after the claim so the row lock is released immediately, before
        the (potentially slow) LLM calls in the processing loop below.
        """
        # Raw SQL bypasses the ORM's write cache - flush first so a job just created
        # via the ORM moments earlier in this same transaction is visible here.
        self.env.flush_all()
        self.env.cr.execute(
            """
            SELECT id FROM ai_callcenter_queue
            WHERE state = 'pending'
            ORDER BY is_vip DESC, create_date ASC
            LIMIT %s
            FOR UPDATE SKIP LOCKED
            """,
            (batch_size,),
        )
        jobs = self.browse([row[0] for row in self.env.cr.fetchall()])
        if jobs:
            jobs.write({"state": "processing"})
            if not odoo_config["test_enable"]:
                self.env.cr.commit()
        return jobs

    def _cron_process_queue(self, batch_size=20, max_retries=1):
        """Drain pending jobs. On failure, immediately hand off to a human — never block chat."""
        jobs = self._claim_pending_jobs(batch_size)
        _logger.info(
            "AI Call Center queue: processing %s pending job(s) (batch_size=%s)",
            len(jobs),
            batch_size,
        )
        for job in jobs:
            # Reactivate whichever company was actually correct when this message
            # arrived (captured on the job at enqueue time, when Odoo's normal
            # per-request/website company resolution had already run) - never the
            # cron user's own default company. Cascades to every downstream
            # self.env.company reference (data-access configs, LLM provider, system
            # prompt, escalation webhooks, automation rules, answer cache) with no
            # need to thread company_id through each of those separately.
            engine = self.env["ai.callcenter.engine"].with_company(
                job.company_id.id or self.env.company.id
            )
            # Already flipped to 'processing' and committed by _claim_pending_jobs.
            try:
                # A DB-level error (not just a Python exception) inside
                # process_incoming_message leaves the cursor's transaction aborted -
                # every query after it, including this except block's own job.write()/
                # _fail_queue_job_with_handoff() calls and the finally's cr.commit(),
                # would then fail too with InFailedSqlTransaction, uncaught (no outer
                # try around the whole loop), killing every remaining job in this batch.
                #
                # REAL BUG, found live 2026-08-17: an earlier version of this fix wrapped
                # this whole block in `with self.env.cr.savepoint():`, matching the 4
                # follow-up crons. That's wrong HERE specifically - unlike those crons,
                # process_incoming_message's own reply-delivery pipeline
                # (_set_livechat_typing -> _flush_livechat_bus, ai_engine_delivery.py)
                # does a REAL cr.commit() almost immediately for every livechat message,
                # to push the typing indicator live. A real commit ends the transaction a
                # savepoint belongs to, so releasing the savepoint on a normal exit then
                # crashed with InvalidSavepointSpecification, which cascaded into
                # InFailedSqlTransaction for the retry bookkeeping below AND the
                # finally's own commit() - silently rolling back the "done" write and
                # leaving the job stuck in 'processing' forever. Invisible to the test
                # suite because _flush_livechat_bus() no-ops under test_enable. Rolling
                # back explicitly (only reachable, like the commit below, outside tests)
                # gives the same protection without the savepoint/commit conflict - a
                # rollback only discards this transaction's own uncommitted work, it
                # can't undo something process_incoming_message already committed.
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
                if not odoo_config["test_enable"]:
                    self.env.cr.rollback()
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
        cron = self.env.ref("kashyap_ai_callcenter.ir_cron_ai_process_queue", raise_if_not_found=False)
        if cron:
            cron._trigger()

from .log_utils import apply_method_logging

apply_method_logging(AICallcenterQueue)
