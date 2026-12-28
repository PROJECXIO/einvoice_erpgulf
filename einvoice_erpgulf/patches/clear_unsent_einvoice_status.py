"""custom_einvoice_status and custom_document_id used to default to "Not Submitted",
the value also stored when the provider refuses an invoice. So an invoice submitted
without "Submit to Tax Authority" (to be sent later) looked refused, and its
Document ID looked set.

Clear them where nothing was ever sent (no custom_submit_response). Real refusals
keep "Not Submitted"; they have the provider's response. Safe to run twice."""

import frappe
from frappe.query_builder.functions import IfNull

PLACEHOLDER = "Not Submitted"


def execute():
	for doctype in ("Sales Invoice", "Purchase Invoice"):
		columns = ("custom_einvoice_status", "custom_document_id", "custom_submit_response")
		if not all(frappe.db.has_column(doctype, c) for c in columns):
			continue
		table = frappe.qb.DocType(doctype)
		(
			frappe.qb.update(table)
			.set(table.custom_einvoice_status, None)
			.where(table.custom_einvoice_status == PLACEHOLDER)
			.where(IfNull(table.custom_submit_response, "") == "")
		).run()
		# never a provider's id: a refusal does not set one
		(
			frappe.qb.update(table)
			.set(table.custom_document_id, None)
			.where(table.custom_document_id == PLACEHOLDER)
		).run()
