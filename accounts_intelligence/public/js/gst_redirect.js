// Accounts Intelligence GST control (gst/boot.py sets frappe.boot.ai_gst_enabled).
// While it is on, IMS decisions and matching are done on Accounts Intelligence's IMS page, through its claim
// guards. India Compliance's GST Invoice Management System and Purchase Reconciliation Tool only lead there:
// their actions are hidden, a note says why, and the page opens. Their server methods stay guarded anyway.
(() => {
	const PAGE = "/intelligence/gst/ims";
	const FORMS = ["GST Invoice Management System", "Purchase Reconciliation Tool"];
	const NOTE = __("GST control is on: IMS decisions and matching are done in Accounts Intelligence.");

	const lead = (frm) => {
		if (!frappe.boot.ai_gst_enabled) return;
		frm.disable_save();
		frm.clear_custom_buttons();
		frm.page.clear_actions_menu();
		frm.page.clear_menu();
		frm.page.clear_secondary_action();
		frm.page.set_primary_action(__("Open IMS in Accounts Intelligence"), () => window.location.assign(PAGE));
		frm.set_intro(NOTE, "blue");
		$(frm.wrapper).find(".form-layout").hide();
		if (!frm.__ai_gst_leaving) {
			frm.__ai_gst_leaving = true;
			const route = frappe.get_route_str();
			// a moment to read the note; nothing happens if the user has left the form meanwhile
			setTimeout(() => {
				if (frappe.get_route_str() === route) window.location.assign(PAGE);
			}, 1500);
		}
	};

	for (const doctype of FORMS) {
		frappe.ui.form.on(doctype, { refresh: lead, onload_post_render: lead });
	}
})();
