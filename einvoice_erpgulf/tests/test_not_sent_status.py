"""E-Invoice Status before any send: empty ("not sent"), never "Not Submitted", the value
a refusal by the provider stores. Test rows are inserted bare and rolled back; the provider
is never called."""

import json
import unittest
from unittest.mock import MagicMock, patch

import frappe

from einvoice_erpgulf.core import status_sync, submit_sales
from einvoice_erpgulf.e_invoice import number_cards

COMPANY = "_Test E-Invoice Status Co"
REFUSAL = '{"status": "error", "message": "rejected by the provider"}'


def add_invoice(doctype, name, **values):
	"""A bare submitted invoice row of COMPANY, posted today. Unsent unless `values` say
	otherwise: the e-invoice columns are set explicitly, as the site's columns may still
	carry the old "Not Submitted" default."""
	row = {
		"custom_einvoice_status": None,
		"custom_document_id": None,
		"custom_submit_response": None,
		"name": name,
		"company": COMPANY,
		"docstatus": 1,
		"posting_date": frappe.utils.nowdate(),
		"modified": frappe.utils.now(),
		"creation": frappe.utils.now(),
		**values,
	}
	table = frappe.qb.DocType(doctype)
	frappe.qb.into(table).columns(*row).insert(*row.values()).run()
	return name


def get_status(doctype, name):
	return frappe.db.get_value(doctype, name, ["custom_einvoice_status", "custom_document_id"])


class RolledBack(unittest.TestCase):
	def setUp(self):
		frappe.db.rollback()
		self.addCleanup(frappe.db.rollback)


class TestFieldDefaults(unittest.TestCase):
	def test_status_and_document_id_have_no_not_submitted_default(self):
		path = frappe.get_app_path("einvoice_erpgulf", "fixtures", "custom_field.json")
		fields = {(f["dt"], f["fieldname"]): f for f in json.load(open(path))}
		for dt in ("Sales Invoice", "Purchase Invoice"):
			for fieldname in ("custom_einvoice_status", "custom_document_id"):
				self.assertFalse(fields[(dt, fieldname)].get("default"), (dt, fieldname))


class TestRefusedSendStillNotSubmitted(unittest.TestCase):
	def test_refused_send_stores_not_submitted(self):
		doc = frappe._dict(doctype="Sales Invoice", name="_TEST-SINV", company=COMPANY)
		doc.db_set = lambda field, value, *a, **k: doc.__setitem__(field, value)
		adapter = MagicMock(AUTO_FETCH_DOCUMENTS_ON_SUBMIT=False)
		adapter.parse_submit_response.return_value = {"success": False}
		with (
			patch.object(frappe.db, "get_value", return_value=1),
			patch.object(frappe.db, "commit"),
			patch.object(submit_sales, "get_active_provider_settings"),
			patch.object(submit_sales, "get_adapter", return_value=adapter),
			patch.object(submit_sales, "send_invoice_to_provider", return_value=(400, {"status": "error"})),
		):
			submit_sales.generate_and_send_einvoice(doc)
		self.assertEqual(doc.custom_einvoice_status, "Not Submitted")


class TestNotSubmittedCard(RolledBack):
	def count(self):
		real_get_all = frappe.get_all

		def companies(doctype, *args, **kwargs):
			if doctype == "Company":
				return [COMPANY]
			return real_get_all(doctype, *args, **kwargs)

		with patch.object(frappe, "get_all", side_effect=companies):
			return number_cards.get_not_submitted_sales_invoices()["value"]

	def test_counts_unsent_and_refused_not_accepted(self):
		add_invoice("Sales Invoice", "_TEST-EINV-SENT", custom_einvoice_status="Success")
		self.assertEqual(self.count(), 0)
		add_invoice("Sales Invoice", "_TEST-EINV-UNSENT")
		add_invoice(
			"Sales Invoice",
			"_TEST-EINV-REFUSED",
			custom_einvoice_status="Not Submitted",
			custom_submit_response=REFUSAL,
		)
		self.assertEqual(self.count(), 2)


class TestStatusSync(RolledBack):
	def test_unsent_invoices_are_not_polled(self):
		add_invoice("Sales Invoice", "_TEST-EINV-PLACEHOLDER", custom_document_id="Not Submitted")
		add_invoice("Sales Invoice", "_TEST-EINV-NO-ID")
		add_invoice(
			"Sales Invoice",
			"_TEST-EINV-SENT",
			custom_einvoice_status="Success",
			custom_document_id="DOC-1",
			custom_reporting_status="pending",
		)
		adapter = MagicMock(
			STATUS_SYNC_ENABLED=True, FINAL_REPORTING_STATUSES=status_sync.DEFAULT_FINAL_STATUSES
		)
		real_get_all = frappe.get_all

		def ours(doctype, *args, **kwargs):
			if doctype in status_sync.INVOICE_DOCTYPES:
				# only the test rows, all of them
				kwargs["filters"] = {**kwargs["filters"], "company": COMPANY}
				kwargs["limit"] = 0
			return real_get_all(doctype, *args, **kwargs)

		with (
			patch.object(frappe, "get_all", side_effect=ours),
			patch.object(status_sync, "_adapter_for", return_value=adapter),
			patch.object(status_sync, "refresh_invoice_status") as refresh,
		):
			status_sync.sync_pending_invoices()
		self.assertEqual([c.args for c in refresh.call_args_list], [("Sales Invoice", "_TEST-EINV-SENT")])


class TestPatch(RolledBack):
	def test_clears_only_unsent_and_is_idempotent(self):
		from einvoice_erpgulf.patches import clear_unsent_einvoice_status

		for doctype in ("Sales Invoice", "Purchase Invoice"):
			unsent = add_invoice(
				doctype,
				f"_TEST-EINV-UNSENT-{doctype}",
				custom_einvoice_status="Not Submitted",
				custom_document_id="Not Submitted",
			)
			refused = add_invoice(
				doctype,
				f"_TEST-EINV-REFUSED-{doctype}",
				custom_einvoice_status="Not Submitted",
				custom_document_id="Not Submitted",
				custom_submit_response=REFUSAL,
			)
			sent = add_invoice(
				doctype,
				f"_TEST-EINV-SENT-{doctype}",
				custom_einvoice_status="Success",
				custom_document_id="DOC-1",
				custom_submit_response='{"status": "accepted"}',
			)
			for _run in range(2):
				clear_unsent_einvoice_status.execute()
				self.assertEqual(get_status(doctype, unsent), (None, None))
				self.assertEqual(get_status(doctype, refused), ("Not Submitted", None))
				self.assertEqual(get_status(doctype, sent), ("Success", "DOC-1"))
