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
