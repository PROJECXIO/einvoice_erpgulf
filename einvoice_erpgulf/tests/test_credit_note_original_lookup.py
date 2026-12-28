"""A received credit note finds its original Purchase Invoice by exact match: the
original's document_identifier inside the stored incoming JSON (parsed, not text-matched),
then Supplier + Bill No. frappe.get_all / frappe.db.get_value are mocked over small
in-memory tables; nothing reads the network or the database."""

import json
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from einvoice_erpgulf.core import incoming

SUPPLIER = "_Test E-Invoice Supplier"
OTHER_SUPPLIER = "_Test Other Supplier"
COMPANY = "_Test E-Invoice Company"


def incoming_row(document_id, submit_response):
	return frappe._dict(document_id=document_id, submit_response=submit_response)


def purchase_invoice(name, bill_no=None, document_id=None, supplier=SUPPLIER, posting_date="2026-11-01",
					 creation="2026-11-01 10:00:00", docstatus=1, is_return=0, company=COMPANY):
	return frappe._dict(name=name, bill_no=bill_no, custom_document_id=document_id, supplier=supplier,
						posting_date=posting_date, creation=creation, docstatus=docstatus,
						is_return=is_return, company=company)


def like_matches(value, pattern):
	"""MariaDB LIKE with the default '\\' escape (case-sensitivity aside)."""
	import re

	regex, i = "", 0
	while i < len(pattern):
		char = pattern[i]
		if char == "\\" and i + 1 < len(pattern):
			regex += re.escape(pattern[i + 1])
			i += 2
			continue
		regex += ".*" if char == "%" else "." if char == "_" else re.escape(char)
		i += 1
	return re.fullmatch(regex, value or "", re.S) is not None


def row_matches(row, filters):
	for field, condition in filters.items():
		value = row.get(field)
		if isinstance(condition, list):
			operator, operand = condition
			if operator == "in" and value not in operand:
				return False
			if operator == "like" and not like_matches(value, operand):
				return False
		elif value != condition:
			return False
	return True


class TestCreditNoteOriginalLookup(FrappeTestCase):
	def lookup(self, original, incoming_rows=(), invoices=(), supplier=SUPPLIER, company=COMPANY):
		self.like_patterns = []

		def get_all(doctype, filters=None, fields=None, pluck=None, order_by=None, limit=None, **kwargs):
			if doctype == "E-Invoice Incoming Invoice":
				self.like_patterns.append(filters["submit_response"][1])
				return [row for row in incoming_rows if row_matches(row, filters)]
			rows = sorted((r for r in invoices if row_matches(r, filters)),
						  key=lambda r: (r.posting_date, r.creation), reverse=True)
			rows = rows[:limit] if limit else rows
			return [r[pluck] for r in rows] if pluck else rows

		def get_value(doctype, filters=None, fieldname=None, *args, order_by=None, **kwargs):
			self.assertEqual(doctype, "Purchase Invoice")
			self.assertEqual(order_by, "posting_date desc, creation desc")
			names = get_all(doctype, filters=filters, pluck="name")
			return names[0] if names else None

		notes = []
		with patch.object(frappe, "get_all", side_effect=get_all), \
				patch.object(frappe.db, "get_value", side_effect=get_value):
			name = incoming._original_purchase_invoice(original, supplier, company, notes)
		return name, notes

	def test_exact_identifier_match(self):
		name, notes = self.lookup(
			"INV-100",
			incoming_rows=[incoming_row("DOC-1", json.dumps({"document_identifier": "INV-100", "status": "ok"}))],
			invoices=[purchase_invoice("PINV-1", bill_no="SOMETHING-ELSE", document_id="DOC-1")],
		)
		self.assertEqual(name, "PINV-1")
		self.assertEqual(notes, [])

	def test_other_json_spacing_and_key_order_still_match(self):
		for stored in (
			'{"status":"ok","document_identifier":"INV-100"}',
			'{\n  "document_identifier" :  "INV-100"\n}',
			json.dumps({"data": {"document_identifier": "INV-100"}}),
			json.dumps([{"document_identifier": "INV-100"}]),
		):
			with self.subTest(stored=stored):
				name, _notes = self.lookup(
					"INV-100",
					incoming_rows=[incoming_row("DOC-1", stored)],
					invoices=[purchase_invoice("PINV-1", document_id="DOC-1")],
				)
				self.assertEqual(name, "PINV-1")

	def test_wildcards_in_identifier_do_not_match_another_document(self):
		# "INV_1%" as a raw LIKE would match "INVX1-999"; escaped, it matches nothing.
		for original in ("INV_1%", "INV%"):
			with self.subTest(original=original):
				name, _notes = self.lookup(
					original,
					incoming_rows=[incoming_row("DOC-1", json.dumps({"document_identifier": "INVX1-999"}))],
					invoices=[purchase_invoice("PINV-1", bill_no="INVX1-999", document_id="DOC-1")],
				)
				self.assertIsNone(name)
				self.assertIn("\\%", self.like_patterns[-1])

	def test_identifier_only_in_references_is_not_the_original(self):
		# a received credit note that itself references INV-100 is not INV-100
		stored = json.dumps({"document_identifier": "CN-1",
							 "document_references": [{"document_identifier": "INV-100"}]})
		name, _notes = self.lookup(
			"INV-100",
			incoming_rows=[incoming_row("DOC-CN", stored)],
			invoices=[purchase_invoice("PINV-CN", document_id="DOC-CN")],
		)
		self.assertIsNone(name)

	def test_unparsable_response_is_skipped(self):
		truncated = json.dumps({"document_identifier": "INV-100", "sender": "x" * 2000})[:1000]
		name, _notes = self.lookup(
			"INV-100",
			incoming_rows=[incoming_row("DOC-1", truncated)],
			invoices=[purchase_invoice("PINV-1", document_id="DOC-1")],
		)
		self.assertIsNone(name)

	def test_other_supplier_is_not_matched(self):
		name, _notes = self.lookup(
			"INV-100",
			incoming_rows=[incoming_row("DOC-1", json.dumps({"document_identifier": "INV-100"}))],
			invoices=[purchase_invoice("PINV-1", bill_no="INV-100", document_id="DOC-1", supplier=OTHER_SUPPLIER)],
		)
		self.assertIsNone(name)

	def test_returns_drafts_and_other_company_are_not_matched(self):
		name, _notes = self.lookup(
			"INV-100",
			invoices=[
				purchase_invoice("PINV-RET", bill_no="INV-100", is_return=1),
				purchase_invoice("PINV-DRAFT", bill_no="INV-100", docstatus=0),
				purchase_invoice("PINV-OTHER-CO", bill_no="INV-100", company="_Test Other Company"),
			],
		)
		self.assertIsNone(name)

	def test_bill_no_fallback(self):
		name, notes = self.lookup(
			"INV-100",
			incoming_rows=[],
			invoices=[purchase_invoice("PINV-1", bill_no="INV-100"),
					  purchase_invoice("PINV-2", bill_no="INV-1000")],
		)
		self.assertEqual(name, "PINV-1")
		self.assertEqual(notes, [])

	def test_several_matches_pick_latest_and_note_it(self):
		name, notes = self.lookup(
			"INV-100",
			invoices=[
				purchase_invoice("PINV-OLD", bill_no="INV-100", posting_date="2026-10-01"),
				purchase_invoice("PINV-NEW", bill_no="INV-100", posting_date="2026-11-15"),
				purchase_invoice("PINV-MID", bill_no="INV-100", posting_date="2026-11-01"),
			],
		)
		self.assertEqual(name, "PINV-NEW")
		self.assertEqual(len(notes), 1)
		self.assertIn("PINV-NEW", notes[0])
		self.assertIn("PINV-OLD", notes[0])

	def test_nothing_found_sets_the_remark(self):
		"""Through create_purchase_invoice_from_fta: no original -> the upstream remark."""
		pi = self.import_credit_note(return_against=None)
		self.assertFalse(pi.get("return_against"))
		self.assertIn("original Purchase Invoice not found", pi.remarks)
		self.assertIn("SUP-INV-0001", pi.remarks)

	def test_found_original_sets_return_against(self):
		pi = self.import_credit_note(return_against="PINV-ORIGINAL")
		self.assertEqual(pi.return_against, "PINV-ORIGINAL")
		self.assertFalse(pi.get("remarks"))

	def import_credit_note(self, return_against):
		invoice_json = {
			"document_type": "381",
			"document_identifier": "SUP-CN-0001",
			"document_references": [{"document_identifier": "SUP-INV-0001"}],
			"invoice_totals": {"tax_amount": 0},
			"invoice_lines": [{"name": "Consulting", "qty": 1, "rate": 100, "amount": 100, "vat_rate": 0}],
		}
		parsed = {"supplier_name": SUPPLIER, "posting_date": "2026-12-01", "currency": "AED",
				  "lines": [{"name": "Consulting", "description": "Consulting", "qty": 1, "rate": 100,
							 "amount": 100, "vat_rate": 0}]}
		incoming_doc = frappe._dict(name="_TEST-INCOMING-1", document_id="DOC-CN-1",
									incoming_invoice_file="/private/files/cn.json")
		file_doc = frappe._dict(get_content=lambda: frappe.as_json(invoice_json))

		class FakePI(frappe._dict):
			def append(self, table, row):
				self.setdefault(table, []).append(frappe._dict(row))

			def insert(self, *args, **kwargs):
				return self

		pi = FakePI(items=[], taxes=[], flags=frappe._dict(), name="_TEST-PINV-NEW")
		pi.meta = frappe._dict(get_field=lambda fieldname: frappe._dict(options="ACC-PINV-.YYYY.-") if fieldname == "naming_series" else None)

		def get_value(doctype, filters=None, *args, **kwargs):
			if doctype == "Supplier":
				return SUPPLIER
			if doctype == "Account":
				return "_Test Account - TC"
			return None

		with patch.object(frappe, "get_doc", side_effect=lambda dt, *a, **k: incoming_doc if dt == "E-Invoice Incoming Invoice" else file_doc), \
				patch.object(frappe, "new_doc", return_value=pi), \
				patch.object(frappe, "has_permission", return_value=True), \
				patch.object(frappe, "get_all", return_value=[]), \
				patch.object(frappe.db, "get_value", side_effect=get_value), \
				patch.object(frappe.db, "exists", return_value=False), \
				patch.object(frappe.db, "sql", return_value=[]), \
				patch.object(frappe.db, "set_value"), \
				patch.object(frappe.db, "commit"), \
				patch.object(incoming, "_company_from_invoice", return_value=COMPANY), \
				patch.object(incoming, "_parse_with_adapter", return_value=parsed), \
				patch.object(incoming, "_item_for_line", return_value="_Test Consulting"), \
				patch.object(incoming, "_payment_means_option", return_value=None), \
				patch.object(incoming, "_original_purchase_invoice", return_value=return_against) as lookup:
			result = incoming.create_purchase_invoice_from_fta("_TEST-INCOMING-1")
		self.assertFalse(result.get("error"), result.get("message"))
		lookup.assert_called_once()
		self.assertEqual(lookup.call_args.args[:3], ("SUP-INV-0001", SUPPLIER, COMPANY))
		return pi
