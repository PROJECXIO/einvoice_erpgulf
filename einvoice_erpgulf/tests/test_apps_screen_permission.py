from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from einvoice_erpgulf import permissions


class TestAppsScreenPermission(FrappeTestCase):
	def test_module_imports_on_this_frappe_version(self):
		# The import that broke on Frappe v15 (frappe.utils.modules exists only from v16).
		self.assertTrue(callable(permissions.get_modules_from_all_apps_for_user))

	def test_administrator_sees_the_tile(self):
		with patch.object(frappe.session, "user", "Administrator"):
			self.assertTrue(permissions.check_app_permission())

	def test_a_failure_hides_the_tile_instead_of_raising(self):
		with (
			patch.object(frappe.session, "user", "someone@example.com"),
			patch.object(permissions, "is_website_user", return_value=False),
			patch.object(permissions, "get_modules_from_all_apps_for_user", side_effect=RuntimeError("boom")),
			patch.object(frappe, "log_error"),
		):
			self.assertFalse(permissions.check_app_permission())

	def test_user_with_an_e_invoice_module_sees_the_tile(self):
		mods = frappe.get_module_list("einvoice_erpgulf")
		with (
			patch.object(frappe.session, "user", "someone@example.com"),
			patch.object(permissions, "is_website_user", return_value=False),
			patch.object(permissions, "get_modules_from_all_apps_for_user", return_value=[{"module_name": mods[0]}]),
		):
			self.assertTrue(permissions.check_app_permission())
