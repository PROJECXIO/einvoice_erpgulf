"""A return of an out-of-scope ("O - Not subject to VAT") sales invoice is sent as type 81,
any other return as 381, as the KGRN and Suntech adapters already do. Flick, Marmin and
A-Cube take the code from profile.sales_invoice_type_code; A-Cube writes it into the UBL
that the shared builder (380 / 381 only) made."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from lxml import etree

from einvoice_erpgulf.countries.ae.profile import PROFILE, sales_invoice_type_code
from einvoice_erpgulf.countries.ae.providers.acube.adapter import NS, ACubeAdapter

from einvoice_erpgulf.countries.ae.providers.flick.sales_json import get_invoice_type_code as flick_code
from einvoice_erpgulf.countries.ae.providers.kgrn.kgrn_json import invoice_type_code as kgrn_code
from einvoice_erpgulf.countries.ae.providers.marmin.adapter import (
	_marmin_sales_invoice_type_code as marmin_code,
)

OUT_OF_SCOPE = "O - Not subject to VAT"
STANDARD = "S - Standard rated"


def invoice(is_return, category):
	return frappe._dict(doctype="Sales Invoice", is_return=is_return, custom_vat_category=category)


def shared_builder_ubl(doc):
	"""What core/standards/ubl/builder.py writes: 380 for an invoice, 381 for a credit note."""
	root, code = ("CreditNote", "381") if doc.is_return else ("Invoice", "380")
	return (
		f'<{root} xmlns="urn:oasis:names:specification:ubl:schema:xsd:{root}-2" xmlns:cbc="{NS["cbc"]}">'
		f"<cbc:ProfileID>P</cbc:ProfileID><cbc:ID>{doc.name}</cbc:ID>"
		f"<cbc:{root}TypeCode>{code}</cbc:{root}TypeCode></{root}>"
	).encode("utf-8")


def acube_code(doc):
	"""Type code in the UBL the A-Cube adapter sends for this Sales Invoice."""
	doc.update(name="_TEST-SINV-1", company="_Test Company", customer="_Test Customer")
	adapter = ACubeAdapter.__new__(ACubeAdapter)  # no settings row needed
	adapter.profile = PROFILE
	with (
		patch.object(adapter, "build_ubl", side_effect=shared_builder_ubl, create=True),
		patch.object(adapter, "_apply_payment_means"),
		patch.object(adapter, "_apply_delivery"),
		patch.object(PROFILE, "transaction_type_flags", return_value="00000000", create=True),
		patch.object(frappe, "get_doc", return_value=frappe._dict()),
	):
		root = etree.fromstring(adapter.build_pint_ae(doc))
	tag = "CreditNoteTypeCode" if doc.is_return else "InvoiceTypeCode"
	return root.find(f"cbc:{tag}", NS).text


class TestOutOfScopeCreditNote(FrappeTestCase):
	CASES = (
		(0, STANDARD, "380"),
		(0, OUT_OF_SCOPE, "480"),
		(1, STANDARD, "381"),
		(1, OUT_OF_SCOPE, "81"),
	)

	def check(self, code_for):
		for is_return, category, expected in self.CASES:
			with self.subTest(is_return=is_return, category=category):
				self.assertEqual(code_for(invoice(is_return, category)), expected)

	def test_flick(self):
		self.check(flick_code)

	def test_marmin(self):
		self.check(marmin_code)

	def test_kgrn_agrees(self):
		self.check(kgrn_code)

	def test_profile(self):
		self.check(sales_invoice_type_code)

	def test_acube(self):
		self.check(acube_code)

	def test_bare_vat_category_code(self):
		self.assertEqual(sales_invoice_type_code(invoice(1, "O")), "81")
		self.assertEqual(sales_invoice_type_code(invoice(0, None)), "380")
