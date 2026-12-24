"""A return of an out-of-scope ("O - Not subject to VAT") sales invoice is sent as type 81,
any other return as 381, as the KGRN and Suntech adapters already do."""

import frappe
from frappe.tests.utils import FrappeTestCase

from einvoice_erpgulf.countries.ae.providers.flick.sales_json import get_invoice_type_code as flick_code
from einvoice_erpgulf.countries.ae.providers.kgrn.kgrn_json import invoice_type_code as kgrn_code
from einvoice_erpgulf.countries.ae.providers.marmin.adapter import (
	_marmin_sales_invoice_type_code as marmin_code,
)

OUT_OF_SCOPE = "O - Not subject to VAT"
STANDARD = "S - Standard rated"


def invoice(is_return, category):
	return frappe._dict(doctype="Sales Invoice", is_return=is_return, custom_vat_category=category)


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
