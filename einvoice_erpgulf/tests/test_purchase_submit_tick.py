"""Purchase Invoice "Submit to Tax Authority" tick, like Sales Invoice's "Submit To FTA":
unticked, a submit neither validates nor sends; the Send Invoice button and the bulk send
still send it, and tick it. The provider is never called: its adapter is mocked."""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from einvoice_erpgulf.core import bulk_send, send_purchase, validation

COMPANY = "_Test E-Invoice Company"


class FakeInvoice(frappe._dict):
	"""A submitted Purchase Invoice: db_set only records the value."""

	def db_set(self, field, value, *args, **kwargs):
		self[field] = value


def make_invoice(ticked, docstatus=1):
	return FakeInvoice(
		doctype="Purchase Invoice",
		name="_TEST-PINV-TICK",
		company=COMPANY,
		docstatus=docstatus,
		custom_submit_to_authority=1 if ticked else 0,
		custom_einvoice_status=None,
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

		self.send = MagicMock(return_value=(200, {"id": "DOC-1"}))
		for target in (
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
