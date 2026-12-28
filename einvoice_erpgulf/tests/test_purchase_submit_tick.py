"""Purchase Invoice "Submit to Tax Authority" tick, like Sales Invoice's "Submit To FTA":
unticked, a submit neither validates nor sends; the Send Invoice button and the bulk send
still send it, and tick it. An invoice made from a received e-invoice (its Document ID is an
E-Invoice Incoming Invoice's) is never sent, ticked or not. The provider is never called:
its adapter is mocked."""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from einvoice_erpgulf.core import bulk_send, send_purchase, submit_sales, validation

COMPANY = "_Test E-Invoice Company"
RECEIVED_DOCUMENT_ID = "_TEST-RECEIVED-DOC-1"


class FakeInvoice(frappe._dict):
	"""A submitted Purchase Invoice: set / db_set only record the value."""

	def db_set(self, field, value, *args, **kwargs):
		self[field] = value

	def set(self, field, value):
		self[field] = value


def make_invoice(ticked, docstatus=1, received=False):
	return FakeInvoice(
		doctype="Purchase Invoice",
		name="_TEST-PINV-TICK",
		company=COMPANY,
		docstatus=docstatus,
		custom_submit_to_authority=1 if ticked else 0,
		custom_einvoice_status=None,
		# what core/incoming.py sets on a Purchase Invoice made from a received e-invoice
		custom_document_id=RECEIVED_DOCUMENT_ID if received else None,
	)


class TestPurchaseSubmitTick(unittest.TestCase):
	def setUp(self):
		self.adapter = MagicMock()
		self.adapter.AUTO_FETCH_DOCUMENTS_ON_SUBMIT = False
		self.adapter.parse_submit_response.return_value = {"success": True, "document_id": "DOC-1"}
		self.company = frappe._dict(
			name=COMPANY,
			custom_einvoice_enabled=1,
			custom_einvoice_provider="",
			country="United Arab Emirates",
		)
		real_get_value = frappe.db.get_value

		def get_value(doctype, name=None, field=None, *args, **kwargs):
			if doctype == "Company" and name == COMPANY:
				return self.company.get(field)
			return real_get_value(doctype, name, field, *args, **kwargs)

		real_get_doc = frappe.get_doc

		def get_doc(*args, **kwargs):
			if args[:2] == ("Company", COMPANY):
				return self.company
			return real_get_doc(*args, **kwargs)

		real_exists = frappe.db.exists

		def exists(doctype, filters=None, *args, **kwargs):
			if doctype == "E-Invoice Incoming Invoice":
				return "_TEST-INCOMING-1" if filters == {"document_id": RECEIVED_DOCUMENT_ID} else None
			return real_exists(doctype, filters, *args, **kwargs)

		self.send = MagicMock(return_value=(200, {"id": "DOC-1"}))
		for target in (
			patch.object(frappe.db, "exists", side_effect=exists),
			patch.object(frappe.db, "get_value", side_effect=get_value),
			patch.object(frappe, "get_doc", side_effect=get_doc),
			patch.object(frappe.db, "commit"),
			patch.object(
				send_purchase, "get_active_provider_settings", return_value=frappe._dict(participant_id="P")
			),
			patch.object(send_purchase, "get_adapter", return_value=self.adapter),
			patch.object(send_purchase, "send_invoice_to_provider", self.send),
			patch.object(send_purchase, "success_log"),
		):
			target.start()
			self.addCleanup(target.stop)

	def submit(self, doc):
		"""What a submit runs: the before_submit and on_submit hooks."""
		validation.validate_accredited_service_provider(doc, "before_submit")
		send_purchase.generate_and_send_einvoice(doc, "on_submit")

	def test_unticked_submit_does_not_validate_or_send(self):
		doc = make_invoice(ticked=False)
		# no provider on the company: validating would throw
		self.submit(doc)
		self.send.assert_not_called()
		self.assertFalse(doc.custom_einvoice_status)

	def test_ticked_submit_validates(self):
		with self.assertRaises(frappe.ValidationError):
			validation.validate_accredited_service_provider(make_invoice(ticked=True), "before_submit")

	def test_ticked_submit_sends(self):
		doc = make_invoice(ticked=True)
		send_purchase.generate_and_send_einvoice(doc, "on_submit")
		self.send.assert_called_once()
		self.assertEqual(doc.custom_einvoice_status, "Success")

	def test_send_button_sends_unticked_and_ticks_it(self):
		doc = make_invoice(ticked=False)
		with (
			patch("einvoice_erpgulf.core.permissions.load_invoice", return_value=doc),
			patch.object(validation, "validate_accredited_service_provider") as validate,
		):
			send_purchase.send_einvoice(doc.name)
		validate.assert_called_once_with(doc)
		self.send.assert_called_once()
		self.assertEqual(doc.custom_submit_to_authority, 1)
		self.assertEqual(doc.custom_einvoice_status, "Success")

	def test_bulk_send_sends_unticked_and_ticks_it(self):
		doc = make_invoice(ticked=False)
		with patch.object(bulk_send, "load_invoice", return_value=doc):
			# one invoice of the bulk send job (core/bulk_send.py)
			outcome = bulk_send.send_one_invoice("Purchase Invoice", doc.name)
		self.assertEqual(outcome, "success")
		self.send.assert_called_once()
		self.assertEqual(doc.custom_submit_to_authority, 1)

	def test_bulk_send_of_a_draft_ticks_it_before_submit(self):
		doc = make_invoice(ticked=False, docstatus=0)
		ticked_at_submit = []
		doc.submit = lambda: ticked_at_submit.append(doc.custom_submit_to_authority)
		with patch.object(bulk_send, "load_invoice", return_value=doc):
			bulk_send.send_one_invoice("Purchase Invoice", doc.name)
		self.assertEqual(ticked_at_submit, [1])

	def test_received_invoice_ticked_submit_is_not_sent_and_unticked(self):
		doc = make_invoice(ticked=True, received=True)
		# no provider on the company: validating would throw
		self.submit(doc)
		self.send.assert_not_called()
		self.assertEqual(doc.custom_submit_to_authority, 0)
		self.assertFalse(doc.custom_einvoice_status)

	def test_received_invoice_send_button_refused(self):
		doc = make_invoice(ticked=False, received=True)
		with patch("einvoice_erpgulf.core.permissions.load_invoice", return_value=doc):
			with self.assertRaisesRegex(frappe.ValidationError, "received from the supplier"):
				send_purchase.send_einvoice(doc.name)
		self.send.assert_not_called()
		self.assertEqual(doc.custom_submit_to_authority, 0)

	def test_received_invoice_skipped_by_bulk_send(self):
		doc = make_invoice(ticked=False, received=True)
		with (
			patch.object(bulk_send, "load_invoice", return_value=doc),
			patch.object(bulk_send, "notify_done"),
			patch.object(frappe, "publish_progress"),
		):
			# the bulk send job (core/bulk_send.py)
			summary = bulk_send.run_bulk_send("Purchase Invoice", [doc.name], user="Administrator")
		self.assertEqual(summary["success"], [])
		self.assertEqual(len(summary["skipped"]), 1)
		self.assertIn(doc.name, summary["skipped"][0])
		self.assertIn("received from the supplier", summary["skipped"][0])
		self.send.assert_not_called()

	def test_received_self_billed_sales_invoice_send_button_refused(self):
		doc = make_invoice(ticked=False, received=True)
		doc.update(doctype="Sales Invoice", custom_submit_to_fta=0)
		with (
			patch("einvoice_erpgulf.core.permissions.load_invoice", return_value=doc),
			patch.object(submit_sales, "send_invoice_to_provider") as send,
		):
			with self.assertRaisesRegex(frappe.ValidationError, "self-billed by the customer"):
				submit_sales.send_einvoice(doc.name)
		send.assert_not_called()
		self.assertEqual(doc.custom_submit_to_fta, 0)
