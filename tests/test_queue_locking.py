# -*- coding: utf-8 -*-
import odoo
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestQueueLocking(TransactionCase):
    """Real bug from the roadmap (0.6): _cron_process_queue used plain search()+write()
    with no row lock, so two concurrent cron runs could both grab and double-process the
    same pending job. _claim_pending_jobs uses FOR UPDATE SKIP LOCKED to prevent that."""

    def test_claim_pending_jobs_flips_state_to_processing(self):
        Queue = self.env["ai.callcenter.queue"].sudo()
        job = Queue.create({"channel_type": "other", "body": "hello"})
        claimed = Queue._claim_pending_jobs(10)
        self.assertIn(job, claimed)
        self.assertEqual(job.state, "processing")

    def test_claim_pending_jobs_ignores_non_pending_jobs(self):
        Queue = self.env["ai.callcenter.queue"].sudo()
        done_job = Queue.create({"channel_type": "other", "body": "already done", "state": "done"})
        claimed = Queue._claim_pending_jobs(10)
        self.assertNotIn(done_job, claimed)

    def test_claim_pending_jobs_respects_batch_size(self):
        Queue = self.env["ai.callcenter.queue"].sudo()
        Queue.create([{"channel_type": "other", "body": f"msg {i}"} for i in range(5)])
        claimed = Queue._claim_pending_jobs(2)
        self.assertEqual(len(claimed), 2)

    def test_claim_pending_jobs_skips_rows_locked_by_concurrent_transaction(self):
        # The real point of this fix: simulate a second, genuinely concurrent DB
        # transaction holding a lock on a pending job, and confirm _claim_pending_jobs
        # skips it instead of racing to claim (and double-process) the same row.
        Queue = self.env["ai.callcenter.queue"].sudo()
        job = Queue.create({"channel_type": "other", "body": "concurrent job"})
        self.env.cr.commit()  # must be visible to a separate connection

        other_cr = odoo.sql_db.db_connect(self.env.cr.dbname).cursor()
        try:
            other_cr.execute(
                "SELECT id FROM ai_callcenter_queue WHERE id = %s FOR UPDATE", (job.id,)
            )
            claimed = Queue._claim_pending_jobs(10)
            self.assertNotIn(
                job, claimed,
                "a row locked by another transaction must be skipped, not claimed",
            )
        finally:
            other_cr.rollback()
            other_cr.close()
            # This test committed - normal TransactionCase rollback won't undo that row.
            self.env.cr.execute("DELETE FROM ai_callcenter_queue WHERE id = %s", (job.id,))
            self.env.cr.commit()
