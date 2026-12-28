"""Rejected / failed invoices no longer hold the places of the status sync batch."""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import nowdate

from einvoice_erpgulf.core import status_sync


class TestStatusSyncBatch(FrappeTestCase):
	def setUp(self):
		names = frappe.get_all("Sales Invoice", filters={"docstatus": 1}, pluck="name", limit=2)
		if len(names) < 2:
			self.skipTest("needs two submitted Sales Invoices")
		self.rejected, self.pending = names

	def tearDown(self):
		frappe.db.rollback()

	def set(self, name, status, modified):
		frappe.db.set_value(
			"Sales Invoice",
			name,
			{
				"custom_reporting_status": status,
				"custom_document_id": f"_test-{name}",
				"custom_document_xml": None,
				"custom_document_pdf": None,
				"posting_date": nowdate(),
				"modified": modified,
			},
			update_modified=False,
		)

	def test_pending_invoice_is_synced_behind_a_rejected_one(self):
		# the rejected invoice is the oldest of all: before the fix it took the only place
		self.set(self.rejected, "rejected", "2000-01-01 00:00:00")
		self.set(self.pending, "pending", "2000-01-02 00:00:00")

		with (
			patch.object(status_sync, "SYNC_BATCH_SIZE", 1),
			patch.object(status_sync, "_adapter_for", return_value=object()),
			patch.object(status_sync, "refresh_invoice_status") as refresh,
			patch.object(status_sync, "attach_missing_documents"),
			patch.object(frappe.db, "commit"),
		):
			status_sync.sync_pending_invoices()

		refreshed = [c.args for c in refresh.call_args_list]
		self.assertIn(("Sales Invoice", self.pending), refreshed)
		self.assertNotIn(("Sales Invoice", self.rejected), refreshed)

	def test_invoice_with_no_status_yet_is_still_synced(self):
		self.set(self.pending, None, "2000-01-01 00:00:00")
		with (
			patch.object(status_sync, "SYNC_BATCH_SIZE", 1),
			patch.object(status_sync, "_adapter_for", return_value=object()),
			patch.object(status_sync, "refresh_invoice_status") as refresh,
			patch.object(frappe.db, "commit"),
		):
			status_sync.sync_pending_invoices()
		self.assertIn(("Sales Invoice", self.pending), [c.args for c in refresh.call_args_list])
