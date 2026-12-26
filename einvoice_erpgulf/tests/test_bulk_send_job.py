"""List view "Send E-Invoices" runs as a background job (core/bulk_send.py).

The endpoint only enqueues the job on the "long" queue and returns a "started" message; a
second send of the same doctype is refused while one is running; the job sends invoice by
invoice, survives a failing one, and notifies the user with the success / skipped / failed
summary. No provider is called: the per-invoice send and the send hook are mocked.
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from einvoice_erpgulf.core import bulk_send, send_purchase, submit_sales


class TestBulkSendEndpoint(unittest.TestCase):
	def start(self, module, doctype, running=False):
		with (
			patch.object(bulk_send, "is_job_enqueued", return_value=running) as enqueued,
			patch.object(frappe, "enqueue") as enqueue,
			patch.object(bulk_send, "send_one_invoice") as send_one,
			patch.object(module, "generate_and_send_einvoice") as send_hook,
		):
			result = module.bulk_send_invoices('["INV-1", "INV-2", "INV-1"]')
		enqueued.assert_called_once_with(bulk_send.get_job_id(doctype))
		# the endpoint no longer sends anything in the request
		send_one.assert_not_called()
		send_hook.assert_not_called()
		return result, enqueue

	def test_sales_send_is_enqueued_on_the_long_queue(self):
		result, enqueue = self.start(submit_sales, "Sales Invoice")
		enqueue.assert_called_once()
		args, kwargs = enqueue.call_args
		self.assertEqual(args, ("einvoice_erpgulf.core.bulk_send.run_bulk_send",))
		self.assertEqual(kwargs["queue"], "long")
		self.assertEqual(kwargs["job_id"], "einvoice_bulk_send::Sales Invoice")
		self.assertTrue(kwargs["deduplicate"])
		self.assertEqual(kwargs["doctype"], "Sales Invoice")
		self.assertEqual(kwargs["invoices"], ["INV-1", "INV-2"])  # duplicates dropped
		self.assertEqual(kwargs["user"], frappe.session.user)
		self.assertTrue(result["started"])
		self.assertEqual(result["count"], 2)
		self.assertIn("background", result["message"])

	def test_purchase_send_has_its_own_job(self):
		_result, enqueue = self.start(send_purchase, "Purchase Invoice")
		self.assertEqual(enqueue.call_args.kwargs["job_id"], "einvoice_bulk_send::Purchase Invoice")
		self.assertEqual(enqueue.call_args.kwargs["doctype"], "Purchase Invoice")

	def test_second_send_is_refused_while_one_runs(self):
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.start(submit_sales, "Sales Invoice", running=True)
		self.assertIn("already running", str(ctx.exception))

	def test_refused_run_enqueues_nothing(self):
		with (
			patch.object(bulk_send, "is_job_enqueued", return_value=True),
			patch.object(frappe, "enqueue") as enqueue,
		):
			with self.assertRaises(frappe.ValidationError):
				submit_sales.bulk_send_invoices(["INV-1"])
		enqueue.assert_not_called()

	def test_empty_selection_is_refused(self):
		with patch.object(frappe, "enqueue") as enqueue:
			with self.assertRaises(frappe.ValidationError):
				submit_sales.bulk_send_invoices("[]")
		enqueue.assert_not_called()


class TestBulkSendJob(unittest.TestCase):
	def setUp(self):
		self.notification = MagicMock()
		real_new_doc = frappe.new_doc

		def new_doc(doctype, *args, **kwargs):
			if doctype == "Notification Log":
				return self.notification
			return real_new_doc(doctype, *args, **kwargs)

		self.patches = {
			"commit": patch.object(frappe.db, "commit"),
			"rollback": patch.object(frappe.db, "rollback"),
			"log_error": patch.object(frappe, "log_error"),
			"progress": patch.object(frappe, "publish_progress"),
			"realtime": patch.object(frappe, "publish_realtime"),
			"new_doc": patch.object(frappe, "new_doc", side_effect=new_doc),
		}
		self.mocks = {}
		for key, target in self.patches.items():
			self.mocks[key] = target.start()
			self.addCleanup(target.stop)

	def run_job(self, outcomes):
		def send_one(doctype, invoice):
			self.assertEqual(doctype, "Sales Invoice")
			outcome = outcomes[invoice]
			if isinstance(outcome, Exception):
				raise outcome
			return outcome

		with patch.object(bulk_send, "send_one_invoice", side_effect=send_one) as sender:
			summary = bulk_send.run_bulk_send("Sales Invoice", list(outcomes), user="someone@example.com")
		return summary, sender

	def test_summary_progress_and_notification(self):
		summary, sender = self.run_job(
			{
				"INV-1": "success",
				"INV-2": "skipped",
				"INV-3": frappe.ValidationError("Provider refused it"),
				"INV-4": "success",
				"INV-5": None,  # e-invoicing off for the company
			}
		)
		self.assertEqual(sender.call_count, 5)  # one failure does not stop the rest
		self.assertEqual(
			summary,
			{
				"success": ["INV-1", "INV-4"],
				"skipped": ["INV-2"],
				"failed": ["INV-3 : Provider refused it"],
			},
		)
		# the failing invoice is rolled back and logged, the others are committed
		self.mocks["rollback"].assert_called_once()
		self.assertGreaterEqual(self.mocks["commit"].call_count, 4)
		self.mocks["log_error"].assert_called_once()
		self.assertEqual(self.mocks["log_error"].call_args.kwargs["reference_name"], "INV-3")

		percents = [c.args[0] for c in self.mocks["progress"].call_args_list]
		self.assertEqual(percents, [0, 20, 40, 60, 80, 100])

		self.mocks["realtime"].assert_called_once_with(
			bulk_send.DONE_EVENT, {"doctype": "Sales Invoice", **summary}, user="someone@example.com"
		)
		values = self.notification.update.call_args.args[0]
		self.assertEqual(values["for_user"], "someone@example.com")
		self.assertEqual(values["type"], "Alert")
		self.assertEqual(
			values["subject"], "E-invoice bulk send finished: 2 sent, 1 skipped, 1 failed"
		)
		for text in ("Submitted Successfully:", "Skipped (Already Submitted):", "Failed:", "INV-3"):
			self.assertIn(text, values["email_content"])
		self.notification.insert.assert_called_once_with(ignore_permissions=True)

	def test_nothing_to_send_still_notifies(self):
		summary, _sender = self.run_job({"INV-1": "skipped"})
		self.assertEqual(summary["skipped"], ["INV-1"])
		self.notification.insert.assert_called_once()

	def test_guest_gets_no_notification_log(self):
		with patch.object(bulk_send, "send_one_invoice", return_value="success"):
			bulk_send.run_bulk_send("Sales Invoice", ["INV-1"], user="Guest")
		self.notification.insert.assert_not_called()


class FakeInvoice(frappe._dict):
	def db_set(self, field, value, *args, **kwargs):
		self[field] = value


class TestSendOneSalesInvoice(unittest.TestCase):
	def send(self, doc, enabled=1):
		with (
			patch.object(bulk_send, "load_invoice", return_value=doc) as load,
			patch.object(frappe.db, "get_value", return_value=enabled),
			patch.object(submit_sales, "generate_and_send_einvoice") as send_hook,
		):
			outcome = bulk_send.send_one_invoice("Sales Invoice", doc.name)
		load.assert_called_once_with("Sales Invoice", doc.name, "submit")
		return outcome, send_hook

	def test_already_sent_is_skipped(self):
		doc = FakeInvoice(name="INV-1", company="C", docstatus=1, custom_einvoice_status="Success")
		outcome, send_hook = self.send(doc)
		self.assertEqual(outcome, "skipped")
		send_hook.assert_not_called()

	def test_submitted_invoice_is_ticked_and_sent(self):
		doc = FakeInvoice(name="INV-1", company="C", docstatus=1, custom_einvoice_status=None)
		outcome, send_hook = self.send(doc)
		self.assertEqual(outcome, "success")
		send_hook.assert_called_once_with(doc)
		self.assertEqual(doc.custom_submit_to_fta, 1)

	def test_draft_is_ticked_then_submitted(self):
		doc = FakeInvoice(name="INV-1", company="C", docstatus=0, custom_einvoice_status=None)
		ticked = []
		doc.submit = lambda: ticked.append(doc.custom_submit_to_fta)
		outcome, send_hook = self.send(doc)
		self.assertEqual(outcome, "success")
		self.assertEqual(ticked, [1])

	def test_company_without_einvoicing_is_left_alone(self):
		doc = FakeInvoice(name="INV-1", company="C", docstatus=1, custom_einvoice_status=None)
		outcome, send_hook = self.send(doc, enabled=0)
		self.assertIsNone(outcome)
		send_hook.assert_not_called()
