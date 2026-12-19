app_name = "accounts_intelligence"
app_title = "Accounts Intelligence"
app_publisher = "Somil Vaishya"
app_description = "Group-level accounting intelligence across company ERPNext sites"
app_email = "somilsearchosis@gmail.com"
app_license = "mit"

# Apps
# ------------------

required_apps = ["frappe", "erpnext"]

# Auth log rows are kept for 180 days, then removed by Frappe's log cleanup. Accepted routine sync rows
# go after 7 days (auth/audit.py, clear_routine_entries).
default_log_clearing_doctypes = {"Accounts Intelligence Auth Log": 180}

# Refuse to hand this app's private keys to API callers; every other Password field works as before.
_IC_IMS = "india_compliance.gst_india.doctype.gst_invoice_management_system.gst_invoice_management_system"
override_whitelisted_methods = {
	"frappe.client.get_password": "accounts_intelligence.overrides.get_password",
	# GST claim register (gst/ims_guard.py): refuse sending IMS actions that would break a claimed bill.
	f"{_IC_IMS}.save_invoices": "accounts_intelligence.gst.ims_guard.save_invoices",
	f"{_IC_IMS}.reset_invoices": "accounts_intelligence.gst.ims_guard.reset_invoices",
	f"{_IC_IMS}.sync_with_gstn_and_reupload": "accounts_intelligence.gst.ims_guard.sync_with_gstn_and_reupload",
}

# GST claim register: refuse IMS actions and link changes that would break a claimed bill (gst/ims_guard.py).
override_doctype_class = {
	"GST Invoice Management System": "accounts_intelligence.gst.ims_guard.GuardedIMS",
	"Purchase Reconciliation Tool": "accounts_intelligence.gst.ims_guard.GuardedPRT",
}

app_logo_url = "/assets/accounts_intelligence/images/accounts-intelligence-logo.svg"

# The tile on the apps screen (/apps on v15, the desktop on v16), for a System Manager and the two app roles
# (roles.py). It opens the dashboard: /intelligence on the group server, and on a company site the server's
# dashboard. `desk_route` is v16's "Open in Desk" link under the tile, to the settings.
add_to_apps_screen = [
	{
		"name": "accounts_intelligence",
		"logo": app_logo_url,
		"title": "Accounts Intelligence",
		"route": "/intelligence",
		"desk_route": "/app/accounts-intelligence-settings",
		"has_permission": "accounts_intelligence.check_app_permission",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/accounts_intelligence/css/accounts_intelligence.css"
# app_include_js = "/assets/accounts_intelligence/js/accounts_intelligence.js"

# include js, css files in header of web template
# web_include_css = "/assets/accounts_intelligence/css/accounts_intelligence.css"
# web_include_js = "/assets/accounts_intelligence/js/accounts_intelligence.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "accounts_intelligence/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# GST control: India Compliance's reconciliation form leads to Accounts Intelligence's IMS page while it is on
# (frappe.boot.ai_gst_enabled, gst/boot.py). Its GST Invoice Management System opens on the desk as it is, for now.
doctype_js = {
	"Purchase Reconciliation Tool": "public/js/gst_redirect.js",
}
boot_session = "accounts_intelligence.gst.boot.boot_session"
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "accounts_intelligence/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "accounts_intelligence.utils.jinja_methods",
# 	"filters": "accounts_intelligence.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "accounts_intelligence.install.before_install"
# after_install = "accounts_intelligence.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "accounts_intelligence.uninstall.before_uninstall"
# after_uninstall = "accounts_intelligence.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "accounts_intelligence.utils.before_app_install"
# after_app_install = "accounts_intelligence.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "accounts_intelligence.utils.before_app_uninstall"
# after_app_uninstall = "accounts_intelligence.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "accounts_intelligence.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"accounts_intelligence.tasks.all"
# 	],
# 	"daily": [
# 		"accounts_intelligence.tasks.daily"
# 	],
# 	"hourly": [
# 		"accounts_intelligence.tasks.hourly"
# 	],
# 	"weekly": [
# 		"accounts_intelligence.tasks.weekly"
# 	],
# 	"monthly": [
# 		"accounts_intelligence.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "accounts_intelligence.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "accounts_intelligence.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "accounts_intelligence.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# GST claim register: keep India Compliance's automatic ITC Claim Period moves off the bills the register
# controls (gst/coupling.py). Installed per process, at the start of every request and background job.
before_request = ["accounts_intelligence.gst.coupling.ensure_installed"]
before_job = ["accounts_intelligence.gst.coupling.ensure_installed"]
# after_request = ["accounts_intelligence.utils.after_request"]

# Job Events
# ----------
# before_job = ["accounts_intelligence.utils.before_job"]
# after_job = ["accounts_intelligence.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"accounts_intelligence.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

scheduler_events = {
	"cron": {
		"*/5 * * * *": ["accounts_intelligence.sync.client.scheduled_sync"],
		# GST claim register: set India Compliance's ITC Claim Period back to the register's value wherever it
		# drifted (gst/coupling.py).
		"*/10 * * * *": ["accounts_intelligence.gst.coupling.scheduled_sweep"],
		# Follow asked-for GSTR-2B regenerations and download when ready (gst/pull.py).
		"*/2 * * * *": ["accounts_intelligence.gst.pull.poll_regenerations"],
		# The GST pages' answers due to be worked out again once their 120 s debounce is up (gst/fresh.py).
		# and the answer to an IMS upload not answered yet, then the GSTIN's IMS downloaded (gst/follow.py).
		"* * * * *": ["accounts_intelligence.gst.fresh.sweep", "accounts_intelligence.gst.follow.sweep"],
	},
	# GST portal pulls through India Compliance, when "Pull from GST Portal" is on (gst/pull.py).
	# Then the autopilot: the routine GST work done by the system itself, when "Autopilot" is on (gst/autopilot.py).
	"hourly_long": [
		"accounts_intelligence.gst.pull.scheduled_pull",
		"accounts_intelligence.gst.autopilot.scheduled_run",
	],
	"daily": [
		"accounts_intelligence.auth.audit.clear_routine_entries",
		# GST reversals: the register's status follows payments (Rule 37) and GSTR-2A (Rule 37A) (gst/reversal/view.py).
		"accounts_intelligence.gst.reversal.view.scheduled_sync",
	],
	# GST: work out GSTR-1 books against the filed return again where needed (gst/sales/gstr1.py), every table of
	# each filed GSTR-3B against the books (gst/liability/gstr3b.py), and the annual return.
	"daily_long": [
		# GST: tie every filed GSTR-3B period out again (gst/tieout.py), so later changes show as drift.
		"accounts_intelligence.gst.tieout.check_all",
		"accounts_intelligence.gst.sales.gstr1.scheduled_compute",
		"accounts_intelligence.gst.liability.gstr3b.scheduled_compute",
		# GST: each GSTIN's annual return (GSTR-9 / 9C) of the current year and, until its due date, the year before
		# (gst/annual/year.py).
		"accounts_intelligence.gst.annual.year.scheduled_compute",
	],
}

# The reconciliation frontend (frontend/) is a single page app: every path under /intelligence serves it.
website_route_rules = [{"from_route": "/intelligence/<path:app_path>", "to_route": "intelligence"}]

# Is Related Party and Related Party PAN on Account (account.py). Added on install and kept current on every
# migrate; removed on uninstall.
# The GST claim register's fields on Purchase Invoice, Bill of Entry and ISD Recipient Invoice (gst/fields.py),
# present only while India Compliance is installed.
# The GST pages' cache-first answers (gst/fresh.py): modified indexed where "records changed since" is counted, and a new
# epoch on every migrate (no answer of the code before a deploy is served after it).
# The stored GSTR-9 years worked out by code since corrected (an older shape): migrate only queues a long-queue job
# that works out again those still due (gst/annual/year.py after_migrate / recompute_outdated).
# The GST Manager role and its read only grants on GST documents and reports (gst/role.py), where India Compliance is
# installed; uninstalling takes the grants back.
after_install = [
	"accounts_intelligence.account.setup",
	"accounts_intelligence.roles.setup",
	"accounts_intelligence.gst.fields.setup",
	"accounts_intelligence.gst.fresh.setup",
	"accounts_intelligence.gst.role.setup",
]
after_migrate = [
	"accounts_intelligence.account.setup",
	"accounts_intelligence.roles.setup",
	"accounts_intelligence.gst.fields.setup",
	"accounts_intelligence.gst.fresh.setup",
	"accounts_intelligence.gst.role.setup",
	"accounts_intelligence.gst.annual.year.after_migrate",
]
before_uninstall = [
	"accounts_intelligence.account.remove",
	"accounts_intelligence.gst.fields.remove",
	"accounts_intelligence.gst.role.remove",
]
# GST claim register (gst/bill_hooks.py): India Compliance's ITC Claim Period follows the register on every bill
# it claims ITC on. These run after India Compliance's own hooks.
_GST_BILL_EVENTS = {
	"validate": "accounts_intelligence.gst.bill_hooks.validate",
	"before_update_after_submit": "accounts_intelligence.gst.bill_hooks.before_update_after_submit",
	"on_update_after_submit": "accounts_intelligence.gst.bill_hooks.on_update_after_submit",
	"on_cancel": "accounts_intelligence.gst.bill_hooks.on_cancel",
}
# GSTR-3B (gst/liability/gstr3b.py): a sales or purchase document, or a GST journal entry, of a filed GSTR-3B period
# marks the period's books stale and works them out again.
_GSTR3B_STALE = "accounts_intelligence.gst.liability.gstr3b.mark_stale"
# The GST pages' short cache (gst/cache.py): a document or record that changes what they show bumps its GSTIN's
# generation (every GSTIN's for settings).
_GST_CACHE = "accounts_intelligence.gst.cache.on_change"
_GST_CACHE_RECORD = "accounts_intelligence.gst.cache.on_record_change"
_GST_CACHE_DOC_EVENTS = {"on_submit": _GST_CACHE, "on_cancel": _GST_CACHE, "on_update_after_submit": _GST_CACHE}
_GST_CACHE_RECORD_EVENTS = {"on_update": _GST_CACHE_RECORD, "on_trash": _GST_CACHE_RECORD}


def _with(events: dict, more: dict) -> dict:
	"""events with more's handlers added after its own."""
	out = dict(events)
	for event, handler in more.items():
		have = out.get(event)
		out[event] = [*(have if isinstance(have, list) else [have] if have else []), handler]
	return out


doc_events = {
	"Account": {"validate": "accounts_intelligence.account.validate"},
	"Purchase Invoice": _with(
		{
			**_GST_BILL_EVENTS,
			"on_submit": _GSTR3B_STALE,
			"on_cancel": [_GST_BILL_EVENTS["on_cancel"], _GSTR3B_STALE],
			"on_update_after_submit": [_GST_BILL_EVENTS["on_update_after_submit"], _GSTR3B_STALE],
		},
		_GST_CACHE_DOC_EVENTS,
	),
	"Bill of Entry": _with(_GST_BILL_EVENTS, _GST_CACHE_DOC_EVENTS),
	"ISD Recipient Invoice": _with(_GST_BILL_EVENTS, _GST_CACHE_DOC_EVENTS),
	# GST journal entries cannot change a locked GSTR-3B period (gst/liability/block.py).
	# Reversal register rows follow their journal entries (gst/reversal/book.py).
	"Journal Entry": {
		"before_submit": "accounts_intelligence.gst.liability.block.before_submit",
		"before_cancel": [
			"accounts_intelligence.gst.liability.block.before_cancel",
			"accounts_intelligence.gst.reversal.book.before_cancel",
		],
		"on_submit": [_GSTR3B_STALE, "accounts_intelligence.gst.reversal.book.on_submit", _GST_CACHE],
		"on_cancel": [_GSTR3B_STALE, "accounts_intelligence.gst.reversal.book.on_cancel", _GST_CACHE],
		"on_trash": "accounts_intelligence.gst.reversal.book.on_trash",
	},
	# When IMS rows last arrived for each GSTIN (gst/stamps.py): India Compliance keeps no such time.
	"GST Inward Supply": {
		"on_update": ["accounts_intelligence.gst.stamps.on_inward_update", _GST_CACHE],
		"on_trash": _GST_CACHE,
	},
	# India Compliance's filing status of a return.
	"GST Return Log": {"on_update": _GST_CACHE, "on_trash": _GST_CACHE},
	# Accounts Intelligence's own GST records and settings; India Compliance's GST Settings (its accounts feed the
	# credit ledger and the books' tax heads): a save makes every GST page's stored answer one of the past.
	"Accounts Intelligence Settings": {"on_update": "accounts_intelligence.gst.cache.on_settings_change"},
	"GST Settings": {"on_update": "accounts_intelligence.gst.cache.on_settings_change"},
	"Accounts Intelligence GST Period": _GST_CACHE_RECORD_EVENTS,
	"Accounts Intelligence GST Return": _GST_CACHE_RECORD_EVENTS,
	"Accounts Intelligence GST Annual": _GST_CACHE_RECORD_EVENTS,
	"Accounts Intelligence GST Reversal": _GST_CACHE_RECORD_EVENTS,
	"Accounts Intelligence GST Review": _GST_CACHE_RECORD_EVENTS,
	"Accounts Intelligence GSTIN Status": _GST_CACHE_RECORD_EVENTS,
	"Accounts Intelligence GST Case": _GST_CACHE_RECORD_EVENTS,
	# Sales (gst/sales/): no submit, cancel or GST-relevant change in a filed GSTR-1 period (block.py); a changed
	# sales document marks its GSTR-1 period stale and recomputes it (gstr1.py).
	"Sales Invoice": {
		"before_submit": "accounts_intelligence.gst.sales.block.before_submit",
		"before_cancel": "accounts_intelligence.gst.sales.block.before_cancel",
		"before_update_after_submit": "accounts_intelligence.gst.sales.block.before_update_after_submit",
		"on_submit": ["accounts_intelligence.gst.sales.gstr1.mark_stale", _GSTR3B_STALE, _GST_CACHE],
		"on_cancel": ["accounts_intelligence.gst.sales.gstr1.mark_stale", _GSTR3B_STALE, _GST_CACHE],
		"on_update_after_submit": ["accounts_intelligence.gst.sales.gstr1.mark_stale", _GSTR3B_STALE, _GST_CACHE],
	},
}

# AI on Frappe Flow (v16.65+; flow_agents.py, flow_tools.py): the GST and inter-company assistants, and every read-only
# tool for agents made in the desk too. Flow reads these after migrate; on a Frappe without Flow nothing reads them.
flow_agents = ["accounts_intelligence.flow_agents.agents"]
flow_tools = [
	f"accounts_intelligence.flow_tools.{name}"
	for name in (
		"gst_verdict", "gst_dashboard", "gst_issues", "gst_compare", "gst_reconciliations", "gst_gstr3b_periods",
		"gst_gstr3b_to_file", "gst_gstr1", "gst_credit_ledger", "gst_itc_bridge", "gst_suppliers", "gst_reversals",
		"gst_calendar", "gst_tds_tcs", "gst_notices", "gst_annual", "gst_setup", "gst_documents",
		"intercompany_summary", "intercompany_pair", "intercompany_open_items", "intercompany_find_document",
		"intercompany_email_facts", "intercompany_related_parties",
	)
]  # fmt: skip
