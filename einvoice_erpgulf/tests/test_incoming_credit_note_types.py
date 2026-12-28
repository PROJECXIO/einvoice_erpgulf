"""A received credit note becomes a return Purchase Invoice, whether it is a tax credit
note (381) or the credit note of a supply out of scope of VAT (81, what we now send for
our own out-of-scope returns). Invoices (380, 480) stay ordinary purchases.

create_purchase_invoice_from_fta runs on a mocked JSON file; nothing reads the network,
and the Purchase Invoice it builds is captured instead of inserted."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from einvoice_erpgulf.core import incoming

COMPANY = "_Test E-Invoice Company"
SUPPLIER = "_Test E-Invoice Supplier"
ORIGINAL_BILL_NO = "SUP-INV-0001"
ORIGINAL_PI = "_TEST-PINV-ORIGINAL"


class FakePurchaseInvoice(frappe._dict):
	"""What frappe.new_doc("Purchase Invoice") returns here: records what is set."""

	def __init__(self):
		super().__init__(items=[], taxes=[], flags=frappe._dict(), name="_TEST-PINV-NEW")
		self.meta = frappe._dict(get_field=self._field)

	@staticmethod
	def _field(fieldname):
		if fieldname == "naming_series":
			return frappe._dict(options="ACC-PINV-.YYYY.-\nACC-PINV-RET-.YYYY.-")
		return None

	def append(self, table, row):
		self[table].append(frappe._dict(row))

	def insert(self, *args, **kwargs):
		self.inserted = True
		return self


def received_json(document_type):
	return {
		"document_type": document_type,
		"document_identifier": "SUP-CN-0001",
		"document_references": [{"document_identifier": ORIGINAL_BILL_NO}],
		"invoice_totals": {"tax_amount": 0},
		"invoice_lines": [{"name": "Consulting", "qty": 2, "rate": 50, "amount": 100, "vat_rate": 0}],
	}


class TestIncomingCreditNoteTypes(FrappeTestCase):
	def import_document(self, document_type, tax_amount=0):
		invoice_json = received_json(document_type)
		invoice_json["invoice_totals"]["tax_amount"] = tax_amount
		parsed = {
			"supplier_name": SUPPLIER,
			"vat_number": None,
			"posting_date": "2026-12-01",
			"currency": "AED",
			"lines": [
				{"name": "Consulting", "description": "Consulting", "qty": 2, "rate": 50, "amount": 100,
				 "vat_rate": 5 if tax_amount else 0}
			],
		}
		incoming_doc = frappe._dict(
			name="_TEST-INCOMING-1",
			document_id="DOC-RECEIVED-1",
			incoming_invoice_file="/private/files/received.json",
			submit_response=None,
		)
		file_doc = frappe._dict(get_content=lambda: frappe.as_json(invoice_json))
		pi = FakePurchaseInvoice()

		def get_doc(doctype, *args, **kwargs):
			return incoming_doc if doctype == "E-Invoice Incoming Invoice" else file_doc

		def get_value(doctype, filters=None, fieldname=None, *args, **kwargs):
			if doctype == "Supplier":
				return SUPPLIER
			if doctype == "Purchase Invoice":
				# the return_against lookup: the supplier's original bill
				self.return_lookup = filters
				return ORIGINAL_PI if filters.get("bill_no") == ORIGINAL_BILL_NO else None
			if doctype == "Account":
				return "_Test VAT - TC" if filters.get("account_type") == "Tax" else "_Test COGS - TC"
			return None

		with (
			patch.object(frappe, "get_doc", side_effect=get_doc),
			patch.object(frappe, "new_doc", return_value=pi),
			patch.object(frappe, "has_permission", return_value=True),
			# _original_purchase_invoice: no incoming document matches the original's
			# identifier, so it falls back to Supplier + Bill No (frappe.db.get_value)
			patch.object(frappe, "get_all", return_value=[]),
			patch.object(frappe.db, "get_value", side_effect=get_value),
			patch.object(frappe.db, "exists", return_value=False),
			patch.object(frappe.db, "sql", return_value=[]),
			patch.object(frappe.db, "set_value"),
			patch.object(frappe.db, "commit"),
			patch.object(incoming, "_company_from_invoice", return_value=COMPANY),
			patch.object(incoming, "_parse_with_adapter", return_value=parsed),
			patch.object(incoming, "_item_for_line", return_value="_Test Consulting"),
			patch.object(incoming, "_payment_means_option", return_value=None),
		):
			result = incoming.create_purchase_invoice_from_fta("_TEST-INCOMING-1")
		self.assertFalse(result.get("error"), result.get("message"))
		self.assertTrue(pi.get("inserted"))
		return pi

	def assert_return(self, pi):
		self.assertEqual(pi.is_return, 1)
		self.assertEqual(pi.return_against, ORIGINAL_PI)
		self.assertEqual(pi.naming_series, "ACC-PINV-RET-.YYYY.-")
		self.assertEqual([row.qty for row in pi["items"]], [-2])

	def test_out_of_scope_credit_note_81_is_a_return(self):
		self.assert_return(self.import_document("81"))

	def test_tax_credit_note_381_is_still_a_return(self):
		pi = self.import_document("381", tax_amount=5)
		self.assert_return(pi)
		self.assertEqual([row.tax_amount for row in pi["taxes"]], [-5])

	def test_invoices_380_and_480_are_not_returns(self):
		for document_type in ("380", "480"):
			with self.subTest(document_type=document_type):
				pi = self.import_document(document_type)
				self.assertFalse(pi.get("is_return"))
				self.assertFalse(pi.get("return_against"))
				self.assertEqual([row.qty for row in pi["items"]], [2])
