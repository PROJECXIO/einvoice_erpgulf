import frappe
from frappe.utils.user import is_website_user

try:  # Frappe v16+
	from frappe.utils.modules import get_modules_from_all_apps_for_user
except ImportError:  # Frappe v15 keeps it in frappe.config
	from frappe.config import get_modules_from_all_apps_for_user


def check_app_permission():
	"""Show the E-Invoice tile on the apps screen only to desk users who can open one of its modules."""
	if frappe.session.user == "Administrator":
		return True

	if is_website_user():
		return False

	try:
		allowed_modules = {m["module_name"] for m in get_modules_from_all_apps_for_user()}
		app_modules = frappe.get_module_list("einvoice_erpgulf")
	except Exception:
		# The apps screen calls this on every load: hide the tile rather than fail the page.
		frappe.log_error(title="E-Invoice apps screen permission check failed")
		return False

	return any(module in allowed_modules for module in app_modules)
