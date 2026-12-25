// Summary of the list view "Send E-Invoices" background job (core/bulk_send.py), with the
// same wording as when the send ran in the request. Loaded on every desk page, so the
// summary shows wherever the user is when the job finishes.
(function () {
    if (window.einvoice_bulk_send_done) return;

    window.einvoice_bulk_send_done = function (summary) {
        if (!summary) return;
        const rows = (list) => list.map((row) => frappe.utils.escape_html(row)).join("<br>");
        let msg = "";

        // the Purchase Invoice list never listed the invoices sent
        if (summary.doctype === "Sales Invoice" && summary.success && summary.success.length) {
            msg += "<b>" + __("Submitted Successfully:") + "</b><br>" + rows(summary.success) + "<br><br>";
        }

        if (summary.skipped && summary.skipped.length) {
            msg += "<b>" + __("Skipped (Already Submitted):") + "</b><br>" + rows(summary.skipped) + "<br><br>";
        }

        if (summary.failed && summary.failed.length) {
            msg += "<b>" + __("Failed:") + "</b><br>" + rows(summary.failed);
        }

        frappe.msgprint(msg || __("No invoices processed."), __("E-Invoice Bulk Send"));

        if (window.cur_list && window.cur_list.doctype === summary.doctype) window.cur_list.refresh();
    };

    $(document).on("app_ready", function () {
        frappe.realtime.on("einvoice_bulk_send_done", window.einvoice_bulk_send_done);
    });
})();
