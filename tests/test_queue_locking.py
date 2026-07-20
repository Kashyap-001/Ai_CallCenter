# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestQueueLocking(TransactionCase):
    """Real bug from the roadmap (0.6): _cron_process_queue used plain search()+write()
    with no row lock, so two concurrent cron runs could both grab and double-process the
    same pending job. _claim_pending_jobs uses FOR UPDATE SKIP LOCKED to prevent that.

    ponytail: the actual cross-connection SKIP LOCKED behavior isn't unit-tested here -
    Odoo's TransactionCase deliberately forbids cr.commit()/rollback() inside a test (it
    raises AssertionError by design, to protect test isolation), which is exactly what a
    real two-connection lock test needs. Verified live instead, outside the test framework,
    via two genuinely separate odoo-bin shell connections (see the ledger entry for this
    fix) - a real FOR UPDATE lock held by a second connection was confirmed to make
    _claim_pending_jobs skip that row. Upgrade path if this ever needs to be a real
    automated regression: a standalone script using psycopg2 directly against a test DB,
    outside Odoo's test runner entirely.
    """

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

    def test_vip_job_claimed_before_older_non_vip(self):
        """8.6 — VIP customers' messages jump ahead of older pending non-VIP ones."""
        Queue = self.env["ai.callcenter.queue"].sudo()
        Partner = self.env["res.partner"].sudo()
        normal = Partner.create({"name": "Normal Customer"})
        vip = Partner.create({"name": "VIP Customer", "ai_cc_vip": True})
        older_normal_job = Queue.create({
            "channel_type": "other", "body": "normal msg", "partner_id": normal.id,
        })
        newer_vip_job = Queue.create({
            "channel_type": "other", "body": "vip msg", "partner_id": vip.id,
        })
        self.assertTrue(newer_vip_job.is_vip)
        self.assertFalse(older_normal_job.is_vip)
        claimed = Queue._claim_pending_jobs(1)
        self.assertEqual(claimed, newer_vip_job)

    def test_is_vip_updates_when_partner_flag_changes(self):
        Partner = self.env["res.partner"].sudo()
        partner = Partner.create({"name": "Toggle VIP Customer"})
        job = self.env["ai.callcenter.queue"].sudo().create({
            "channel_type": "other", "body": "msg", "partner_id": partner.id,
        })
        self.assertFalse(job.is_vip)
        partner.ai_cc_vip = True
        self.assertTrue(job.is_vip)

    def test_bulk_retry_action_resets_multiple_failed_jobs(self):
        """8.7 — action_retry() already supports acting on a whole recordset; this
        confirms the bulk-retry server action's code (records.action_retry()) works
        the same way it would when triggered from the list view's selection toolbar."""
        Queue = self.env["ai.callcenter.queue"].sudo()
        failed_jobs = Queue.create([
            {"channel_type": "other", "body": "msg 1", "state": "failed", "error_message": "boom"},
            {"channel_type": "other", "body": "msg 2", "state": "failed", "error_message": "boom"},
        ])
        failed_jobs.action_retry()
        self.assertTrue(all(job.state == "pending" for job in failed_jobs))
        self.assertTrue(all(not job.error_message for job in failed_jobs))
