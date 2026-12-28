"""Validations hooked on Company and on Sales / Purchase Invoice."""
import frappe
from frappe import _
from einvoice_erpgulf.core.registry import assert_provider_registered, get_profile_for_country

def validate_company_provider(doc, method=None):
    """Company.validate: the chosen provider must have an adapter registered
    in hooks.py for the company's country. Refuse here, on the Company form,
    rather than later on Provider Settings or at invoice submit."""
    provider = doc.get("custom_einvoice_provider")
    if not provider:
        return
    profile = get_profile_for_country(doc.get("country"))
    assert_provider_registered(provider, country_code=profile.country_code)


def block_cancel_if_reported(doc, method=None):
    """before_cancel on Sales / Purchase Invoice: an invoice that reached the
    tax authority (or is on its way) cannot be cancelled in ERPNext; the only valid
    reversal is a credit / debit note that is itself reported."""
    reporting = (doc.get("custom_reporting_status") or "").strip().lower()
    einvoice = (doc.get("custom_einvoice_status") or "").strip().lower()

    # Never accepted by the tax authority -> safe to cancel
    if reporting in ("failed", "rejected"):
        return
    if einvoice != "success" and reporting not in ("reported", "pending"):
        return

    frappe.throw(
        _(
            "This invoice has already been sent for e-invoicing "
            "(reporting status: {0}) and cannot be cancelled. "
            "Create a Credit Note (Return) against it instead."
        ).format(reporting or "awaiting"),
        title=_("Cancellation not allowed"),
    )


def submit_tick_field(doctype):
    """The "Submit to Tax Authority" check on the invoice: ticked, the invoice is
    sent on submit; unticked, it is sent later with the E-Invoice button."""
    return "custom_submit_to_fta" if doctype == "Sales Invoice" else "custom_submit_to_authority"


def is_received_einvoice(doc):
    """True for an invoice made from an e-invoice the company received (core/incoming.py):
    a supplier's invoice imported as a Purchase Invoice, or a customer's self-billed
    document imported as a Sales Invoice. Its Document ID is the received document's, so
    an E-Invoice Incoming Invoice has it. The other party issued and reported it already:
    it is never sent again."""
    document_id = doc.get("custom_document_id")
    return bool(document_id) and bool(
        frappe.db.exists("E-Invoice Incoming Invoice", {"document_id": document_id})
    )


def received_einvoice_message(doc):
    """Why a received invoice is not sent (Send Invoice button, bulk send, ticked submit)."""
    if doc.doctype == "Sales Invoice":
        return _(
            "This invoice was self-billed by the customer and received through e-invoicing; "
            "it has already been issued and reported. Nothing to send."
        )
    return _(
        "This invoice was received from the supplier through e-invoicing; "
        "it has already been issued and reported. Nothing to send."
    )


def validate_accredited_service_provider(doc, method=None):
    """Runs before a Sales/Purchase Invoice is submitted. """
    tick = submit_tick_field(doc.doctype)
    if method == "before_submit" and doc.get(tick) and is_received_einvoice(doc):
        # Ticked by hand on a received invoice: untick it (saved with the submit, so the
        # form shows what happened) and say why nothing is sent.
        doc.set(tick, 0)
        frappe.msgprint(received_einvoice_message(doc), indicator="orange", alert=True)
    if method == "before_submit" and not doc.get(tick):
        return  # normal submit; checks run when the E-Invoice button sends it
    company_doc = frappe.get_doc("Company", doc.company)

    if not company_doc.custom_einvoice_enabled:
        return

    provider = company_doc.custom_einvoice_provider
    if not provider:
        frappe.throw(_(
            "Select an E-Invoice Provider on {0} before submitting e-invoices."
        ).format(doc.company))

    # Fail here, with a clear message, rather than deep inside submit.
    assert_provider_registered(provider, company=doc.company)

    # Country rules (profile.validate_document) before anything is sent.
    get_profile_for_country(company_doc.country).validate_document(doc)

    has_settings = frappe.db.exists(
        "E-Invoice Provider Settings",
        {"company": doc.company, "provider": provider, "enabled": 1},
    )
    if not has_settings:
        frappe.throw(_(
            "No enabled E-Invoice Provider Settings found for {0} under {1}. "
            "Set up its credentials before submitting e-invoices."
        ).format(provider, doc.company))

    validate_party_address(doc)



def get_address_required_fields():
    return [
        ("address_line1", _("Address Line 1")),
        ("city", _("City")),
        # ("pincode", _("Postal Code")),
        ("country", _("Country")),
        # ("email_id", _("Email Address")),
        # ("phone", _("Phone")),
    ]

def validate_party_address(doc):
    """Customer (Sales) / Supplier (Purchase) address must have every field
    e-invoicing needs. Lists all missing fields in one message."""
    if doc.doctype == "Sales Invoice":
        party_type, party = "Customer", doc.customer
        address_name = doc.get("customer_address") or frappe.db.get_value(
            "Customer", party, "customer_primary_address"
        )
    else:
        party_type, party = "Supplier", doc.supplier
        address_name = doc.get("supplier_address") or frappe.db.get_value(
            "Supplier", party, "supplier_primary_address"
        )

    if not address_name:
        frappe.throw(
            _("No address found for {0} <b>{1}</b>. Please add an address and select it on the invoice.").format(
                party_type, party
            ),
            title=_("Address Required"),
        )

    address = frappe.get_doc("Address", address_name)
    missing = [label for field, label in get_address_required_fields() if not (address.get(field) or "").strip()]

    # Emirate only for UAE addresses
    if (address.country or "").strip().lower() in ("united arab emirates", "uae") and not (
        address.get("emirate") or ""
    ).strip():
        missing.append(_("Emirate"))

    if missing:
        frappe.throw(
            _("Please fill these fields in {0} Address <b>{1}</b>:<br><br>• {2}").format(
                party_type, address.name, "<br>• ".join(missing)
            ),
            title=_("Address Details Missing"),
        )
  
def success_log(
    title=None,
    document_id=None,
    participant_id=None,
    invoice_number=None,
    reporting_status=None,
    exchange_status=None,
    status=None,
    submit_response=None,
):
    """Create E-Invoice Success Log"""

    try:
        log = frappe.get_doc(
            {
                "doctype": "E-Invoice Success Log",
                "title":  "E-Invoice Submitted Successfully",
                "document_id": document_id,
                "participant_id": participant_id,
                "invoice_number": invoice_number,
                "reporting_status": reporting_status,
                "exchange_status": exchange_status,
                "status": status,
                "submit_response": (
                    frappe.as_json(submit_response)
                    if isinstance(submit_response, (dict, list))
                    else submit_response
                ),
            }
        )

        log.insert(ignore_permissions=True)
        frappe.db.commit()

        return log.name

    except (
        ValueError,
        TypeError,
        KeyError,
        frappe.ValidationError,
    ) as e:
        frappe.log_error(
            title="E-Invoice Success Log Error",
            message=frappe.get_traceback(),
        )

        frappe.throw(_("Error in e-invoice success log: {0}").format(str(e)))