// Utility function to extend existing listview events
function extend_listview_event(doctype, event, callback) {

    if (!frappe.listview_settings[doctype]) {
        frappe.listview_settings[doctype] = {};
    }

    const old_event = frappe.listview_settings[doctype][event];

    frappe.listview_settings[doctype][event] = function (listview) {

        if (old_event) {
            old_event(listview);
        }

        callback(listview);
    };
}


// Extend Sales Invoice ListView
extend_listview_event("Sales Invoice", "onload", function (listview) {

    console.log("E-Invoice Bulk Submission Script Loaded");

    listview.page.add_action_item(
        __("Send E-Invoices"),
        function () {

            const selected = listview.get_checked_items();

            if (!selected.length) {
                frappe.msgprint(__('Please select at least one Sales Invoice.'));
                return;
            }

            // Optional: require more than one invoice
            if (selected.length < 2) {
                frappe.msgprint(__('Please select more than one invoice.'));
                return;
            }

            let invoice_names = selected.map(d => d.name);

            // The send runs in the background (core/bulk_send.py): the call returns at
            // once, progress shows in the progress bar, and the summary comes back as the
            // "einvoice_bulk_send_done" realtime event (and a notification).
            frappe.call({
                method: "einvoice_erpgulf.core.submit_sales.bulk_send_invoices",
                args: {
                    invoices: invoice_names
                },
                freeze: true,
                freeze_message: __("Submitting e-invoices..."),

                callback: function (r) {
                    if (!r.message) {
                        frappe.msgprint(__('Server did not return a response.'));
                        return;
                    }

                    frappe.show_alert({ message: r.message.message, indicator: "blue" }, 8);

                    // Uncheck rows
                    listview.check_all(false);
                }
            });

        }
    );

    console.log('Custom "Send E-Invoices" action added.');
});

// Summary of the background send, same wording as when it ran in the request
// registered once per page: the list script can run again
if (!window.einvoice_bulk_send_done_sales) {
    window.einvoice_bulk_send_done_sales = function (summary) {
        if (!summary || summary.doctype !== "Sales Invoice") return;

        let msg = "";

        if (summary.success && summary.success.length) {
            msg += "<b>" + __("Submitted Successfully:") + "</b><br>" +
                summary.success.map(frappe.utils.escape_html).join("<br>") + "<br><br>";
        }

        if (summary.skipped && summary.skipped.length) {
            msg += "<b>" + __("Skipped (Already Submitted):") + "</b><br>" +
                summary.skipped.map(frappe.utils.escape_html).join("<br>") + "<br><br>";
        }

        if (summary.failed && summary.failed.length) {
            msg += "<b>" + __("Failed:") + "</b><br>" +
                summary.failed.map(frappe.utils.escape_html).join("<br>");
        }

        frappe.msgprint(msg || __("No invoices processed."), __("E-Invoice Bulk Send"));

        // Refresh list
        if (window.cur_list && window.cur_list.doctype === "Sales Invoice") window.cur_list.refresh();
    };
    frappe.realtime.on("einvoice_bulk_send_done", window.einvoice_bulk_send_done_sales);
}
