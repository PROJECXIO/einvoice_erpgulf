"""List view "Send E-Invoices" (Sales and Purchase Invoice) as a background job.

The endpoint (``bulk_send_invoices`` in submit_sales / send_purchase) only checks the
selection and enqueues ``run_bulk_send`` on the "long" queue, one job per doctype per site.
A second send of the same doctype is refused while one is queued or running.

The job sends the invoices one by one as the user who started it (their submit permission
is checked per invoice), commits after each one, and publishes progress to that user. When
done, it sends that user the success / skipped / failed summary as a realtime event and a
Notification Log, so the result is still there after a page reload.

It is safe to run again: an invoice already sent (status "Success") is skipped, so is one
received through e-invoicing (validation.is_received_einvoice), with the reason; a
failed invoice is rolled back and logged without stopping the others.
"""

import frappe
from frappe import _
from frappe.utils import escape_html
from frappe.utils.background_jobs import is_job_enqueued

from einvoice_erpgulf.core.permissions import load_invoice
from einvoice_erpgulf.core.validation import is_received_einvoice, received_einvoice_message, submit_tick_field

DONE_EVENT = "einvoice_bulk_send_done"
# what sends a submitted invoice (also the on_submit hook)
SEND_HOOKS = {
	"Sales Invoice": "einvoice_erpgulf.core.submit_sales.generate_and_send_einvoice",
	"Purchase Invoice": "einvoice_erpgulf.core.send_purchase.generate_and_send_einvoice",
}


def get_job_id(doctype):
	return f"einvoice_bulk_send::{doctype}"


def start_bulk_send(doctype, invoices):
	"""Enqueue the bulk send and return the "started" message for the list view."""
	if isinstance(invoices, str):
		invoices = frappe.parse_json(invoices)
	invoices = list(dict.fromkeys(name for name in invoices or [] if name))
	if not invoices:
		frappe.throw(_("Please select at least one invoice."))

	job_id = get_job_id(doctype)
	if is_job_enqueued(job_id):
		frappe.throw(
			_("A bulk e-invoice send is already running. Wait for it to finish, then try again.")
		)

	frappe.enqueue(
		"einvoice_erpgulf.core.bulk_send.run_bulk_send",
		queue="long",
		timeout=max(1500, 60 * len(invoices)),
		job_id=job_id,
		deduplicate=True,
		doctype=doctype,
		invoices=invoices,
		user=frappe.session.user,
	)
	return {
		"started": True,
		"count": len(invoices),
		"message": _(
			"Sending {0} e-invoice(s) in the background. You will be notified when it finishes."
		).format(len(invoices)),
	}


def run_bulk_send(doctype, invoices, user=None):
	"""The background job. Returns the summary it notifies."""
	user = user or frappe.session.user
	summary = {"success": [], "skipped": [], "failed": []}
	total = len(invoices)

	for done, invoice in enumerate(invoices):
		frappe.publish_progress(
			done * 100 / total,
			title=_("Sending E-Invoices"),
			description=_("{0} of {1}: {2}").format(done + 1, total, invoice),
		)
		try:
			outcome = send_one_invoice(doctype, invoice)
			frappe.db.commit()
			# an outcome may come with the reason: ("skipped", why)
			outcome, reason = outcome if isinstance(outcome, tuple) else (outcome, None)
			if outcome:
				summary[outcome].append(f"{invoice} : {reason}" if reason else invoice)
		except Exception as e:
			frappe.db.rollback()
			frappe.log_error(
				title=f"E-Invoice Bulk Submission Error: {invoice}",
				message=frappe.get_traceback(),
				reference_doctype=doctype,
				reference_name=invoice,
			)
			summary["failed"].append(f"{invoice} : {e}")
		# send_invoice_to_provider msgprints each response; nobody reads them in a job
		frappe.clear_messages()

	frappe.publish_progress(100, title=_("Sending E-Invoices"))
	notify_done(doctype, summary, user)
	return summary


def send_one_invoice(doctype, invoice):
	"""One invoice of the job: "success", "skipped" (already sent), ("skipped", reason)
	(received through e-invoicing), or None (e-invoicing off for the company, or a
	cancelled invoice). Raises on a failure. The bulk send always sends, so it ticks
	"Submit to FTA" / "Submit to Tax Authority" first."""
	doc = load_invoice(doctype, invoice, "submit")

	# Skip already submitted invoices
	if doc.custom_einvoice_status == "Success":
		return "skipped"

	# The other party's own e-invoice, imported: never sent by us
	if is_received_einvoice(doc):
		return "skipped", received_einvoice_message(doc)

	if not frappe.db.get_value("Company", doc.company, "custom_einvoice_enabled"):
		return None

	tick = submit_tick_field(doctype)
	# Draft -> submit; the on_submit hook sends it
	if doc.docstatus == 0:
		doc.update({tick: 1})
		doc.submit()
		return "success"

	# Already submitted -> send it now
	if doc.docstatus == 1:
		doc.db_set(tick, 1)
		frappe.get_attr(SEND_HOOKS[doctype])(doc)
		return "success"

	return None


def notify_done(doctype, summary, user):
	"""Realtime event for an open page, Notification Log for after a reload."""
	frappe.publish_realtime(DONE_EVENT, {"doctype": doctype, **summary}, user=user)

	if not user or user == "Guest":
		return
	notification = frappe.new_doc("Notification Log")
	notification.update(
		{
			"for_user": user,
			"type": "Alert",
			"document_type": doctype,
			"subject": _("E-invoice bulk send finished: {0} sent, {1} skipped, {2} failed").format(
				len(summary["success"]), len(summary["skipped"]), len(summary["failed"])
			),
			"email_content": summary_html(summary),
		}
	)
	notification.insert(ignore_permissions=True)
	frappe.db.commit()


def summary_html(summary):
	"""The same wording the list view showed when the send ran in the request."""
	parts = []
	for key, label in (
		("success", _("Submitted Successfully:")),
		("skipped", _("Skipped (Already Submitted):")),
		("failed", _("Failed:")),
	):
		if summary[key]:
			rows = "<br>".join(escape_html(row) for row in summary[key])
			parts.append(f"<b>{label}</b><br>{rows}")
	return "<br><br>".join(parts) or _("No invoices processed.")
