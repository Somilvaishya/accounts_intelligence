const ADMIN = "accounts_intelligence.auth.admin";
const STATUS_COLOUR = {
	Connected: "green",
	"Waiting for approval": "orange",
	"Not connected": "gray",
	"Not authorised": "red",
	Error: "red",
};

frappe.ui.form.on("Accounts Intelligence Settings", {
	refresh(frm) {
		// Plain HTTP only works in developer mode. Elsewhere the switch is shown only while it is on, so it can be turned off.
		frm.toggle_display("allow_http_for_testing", Boolean(frappe.boot.developer_mode || frm.doc.allow_http_for_testing));
		setup_gst_roles(frm);
		frm.set_intro("");
		if (!frm.doc.mode) {
			frm.set_intro(__("Choose this site's mode and save. A key pair for this site is created on the first save."), "blue");
			return;
		}
		if (frm.doc.mode === "Client") setup_client(frm);
		if (frm.doc.mode === "Server") setup_server(frm);
		setup_key_buttons(frm);
	},
});

// GST account roles (gst/account_roles.py): proposed from the account names, mapped on request; nothing is written
// until the button in the dialog is pressed, and nothing is ever deleted or disabled.
const ROLES = "accounts_intelligence.gst.account_roles";

function setup_gst_roles(frm) {
	if (!frm.doc.gst_enabled || frm.is_dirty()) return;
	frm.add_custom_button(__("Suggest GST account roles"), () => suggest_gst_roles(frm), __("GST"));
}

function roles_table(columns, rows) {
	const esc = frappe.utils.escape_html;
	if (!rows.length) return `<p class="text-muted">${__("None.")}</p>`;
	const head = columns.map(([label]) => `<th>${esc(label)}</th>`).join("");
	const body = rows.map((row) => `<tr>${columns.map(([, value]) => `<td>${esc(String(value(row) ?? ""))}</td>`).join("")}</tr>`).join("");
	return `<table class="table table-bordered table-condensed small"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}

function suggest_gst_roles(frm) {
	frappe.call({ method: `${ROLES}.suggest`, type: "GET", freeze: true }).then(({ message: found }) => {
		if (!found) return;
		const fresh = found.rows.filter((r) => !r.mapped && !r.mapped_as);
		const html = [
			`<h5>${__("To map ({0})", [fresh.length])}</h5>`,
			roles_table([[__("GSTIN"), (r) => r.gstin], [__("Role"), (r) => r.role], [__("Head"), (r) => r.tax_head], [__("Account"), (r) => r.account], [__("Why"), (r) => r.why]], fresh),
			`<h5>${__("Cannot be placed: map by hand ({0})", [found.unplaced.length])}</h5>`,
			roles_table([[__("Account"), (r) => r.account], [__("Role"), (r) => r.role], [__("Why"), (r) => r.why]], found.unplaced),
			`<h5>${__("Look redundant or legacy ({0})", [found.redundant.length])}</h5>`,
			roles_table([[__("Account"), (r) => r.account], [__("Why"), (r) => r.why], [__("Advice"), (r) => r.advice], [__("Entries"), (r) => r.gl_entries], [__("Balance"), (r) => format_currency(r.balance)]], found.redundant),
			`<h5>${__("Under the wrong root type ({0})", [found.classification.length])}</h5>`,
			roles_table([[__("Account"), (r) => r.account], [__("Is under"), (r) => r.root_type], [__("Belongs under"), (r) => r.expected], [__("Why"), (r) => r.why]], found.classification),
		].join("");
		const dialog = new frappe.ui.Dialog({
			title: __("Suggested GST account roles"),
			size: "extra-large",
			fields: [{ fieldtype: "HTML", fieldname: "body", options: html }],
			primary_action_label: fresh.length ? __("Map the {0} rows", [fresh.length]) : __("Close"),
			primary_action() {
				if (!fresh.length) return dialog.hide();
				frappe.call({ method: `${ROLES}.apply_suggestion`, freeze: true }).then(({ message }) => {
					dialog.hide();
					frappe.show_alert({ message: __("{0} rows mapped", [message ? message.added : 0]), indicator: "green" });
					frm.reload_doc();
				});
			},
		});
		dialog.show();
	});
}

function setup_key_buttons(frm) {
	const group = __("Key");
	if (frm.doc.mode === "Client" && frm.doc.server_public_key && frm.doc.connection_status === "Connected") {
		frm.add_custom_button(
			__("Rotate Key"),
			() => {
				frappe.confirm(
					__(
						"Create a new key for this site and switch to it? The server checks the new key at this site's address and keeps the approval. If it is interrupted, click Rotate Key again."
					),
					() => run(frm, "client_rotate_key").then(show_key_result)
				);
			},
			group
		);
	}
	frm.add_custom_button(
		__("Regenerate Key"),
		() => {
			const consequence =
				frm.doc.mode === "Client"
					? __("The server stops accepting this site until its admin resets this site's row and approves it again. Use Rotate Key instead unless the current key may be known to someone else.")
					: __("Every client must click Reset Connection, check the new fingerprint and connect again. Their approvals stay valid.");
			frappe.confirm(`<p>${__("Replace this site's key pair now?")}</p><p>${consequence}</p>`, () =>
				run(frm, "regenerate_key").then(show_key_result)
			);
		},
		group
	);
}

function show_key_result(result) {
	if (!result) return;
	if (!result.ok) {
		frappe.msgprint({ title: __("Key not changed"), message: frappe.utils.escape_html(result.message), indicator: "red" });
		return;
	}
	const fingerprint = `<p>${__("New fingerprint")}: <code>${frappe.utils.escape_html(result.own_fingerprint || result.fingerprint || "")}</code></p>`;
	const message = result.message ? `<p>${frappe.utils.escape_html(result.message)}</p>` : `<p>${__("The server accepted the new key. This site stays connected.")}</p>`;
	frappe.msgprint({ title: __("Key replaced"), message: message + fingerprint, indicator: "green" });
}

function setup_client(frm) {
	const status = frm.doc.connection_status || "Not connected";
	let intro = __("Connection: {0}", [`<b>${frappe.utils.escape_html(__(status))}</b>`]);
	if (frm.doc.last_error) intro += `<br>${frappe.utils.escape_html(frm.doc.last_error)}`;
	frm.set_intro(intro, STATUS_COLOUR[status] || "gray");

	frm.add_custom_button(__("Connect to Server"), () => {
		run(frm, "client_connect").then(show_client_result);
	});
	if (frm.doc.server_public_key) {
		frm.add_custom_button(__("Test Connection"), () => {
			run(frm, "client_test").then(show_client_result);
		});
		if (frm.doc.sync_enabled && frm.doc.connection_status === "Connected") {
			frm.add_custom_button(__("Sync Now"), () => {
				run(frm, "client_sync_now").then((result) => {
					if (result && result.ok) frappe.show_alert({ message: __("Sync started. Reload in a minute to see the result."), indicator: "blue" });
				});
			});
		}
		frm.add_custom_button(__("Reset Connection"), () => {
			frappe.confirm(
				__("Forget the saved server key? Click Connect to Server afterwards. The server's approval stays valid as long as this site's own key is unchanged."),
				() => run(frm, "client_reset")
			);
		});
	}
}

function show_client_result(result) {
	if (!result) return;
	if (!result.ok) {
		frappe.msgprint({ title: __("Not connected"), message: frappe.utils.escape_html(result.message), indicator: "red" });
		return;
	}
	const fingerprints = `
		<p>${__("Both admins should see the same two fingerprints:")}</p>
		<p>${__("This site")}: <code>${frappe.utils.escape_html(result.own_fingerprint || "")}</code><br>
		${__("Server")}: <code>${frappe.utils.escape_html(result.server_fingerprint || "")}</code></p>`;
	const message =
		result.status === "Connected"
			? `<p>${__("The server accepted this site.")}</p>`
			: `<p>${__("The server has the request. Its admin now has to approve this site.")}</p>${fingerprints}`;
	frappe.msgprint({ title: __(result.status), message, indicator: STATUS_COLOUR[result.status] || "blue" });
}

function setup_server(frm) {
	const rows = frm.doc.allowed_sites || [];
	const waiting = rows.filter((r) => r.status === "Pending" && r.public_key).length;
	const active = rows.filter((r) => r.status === "Active").length;
	let intro = __("{0} connected, {1} waiting for approval. This site's fingerprint: {2}", [
		active,
		waiting,
		`<code>${frappe.utils.escape_html(frm.doc.key_fingerprint || "")}</code>`,
	]);
	const late = late_sites(frm, rows);
	if (late.length) {
		intro += `<br>${__("No sync for more than twice the interval: {0}", [late.map((r) => frappe.utils.escape_html(r.site_url)).join(", ")])}`;
	}
	frm.set_intro(intro, waiting || late.length ? "orange" : "blue");

	const grid = frm.fields_dict.allowed_sites.grid;
	grid.add_custom_button(__("Approve Selected"), () => act(frm, "server_approve", __("Approve")));
	grid.add_custom_button(__("Revoke Selected"), () => act(frm, "server_revoke", __("Revoke")));
	grid.add_custom_button(__("Reset Selected"), () => act(frm, "server_reset", __("Reset")));
	grid.add_custom_button(__("Resync Selected"), () => act(frm, "server_resync", __("Resync")));
}

const SYNC_MINUTES = { "5 minutes": 5, "15 minutes": 15, "30 minutes": 30, "1 hour": 60, "6 hours": 360, "1 day": 1440 };

function late_sites(frm, rows) {
	// Only sites that have synced at least once: a site that never turned sync on is not late.
	const limit = 2 * (SYNC_MINUTES[frm.doc.sync_every] || 15);
	const now = frappe.datetime.system_datetime();
	return rows.filter((r) => r.status === "Active" && r.last_sync_on && frappe.datetime.get_minute_diff(now, r.last_sync_on) > limit);
}

function act(frm, method, label) {
	const rows = frm.fields_dict.allowed_sites.grid.get_selected_children();
	if (!rows.length) {
		frappe.msgprint(__("Select one or more sites first."));
		return;
	}
	const lines = rows
		.map((r) => `<li>${frappe.utils.escape_html(r.site_url)}: <code>${frappe.utils.escape_html(r.fingerprint || __("no key yet"))}</code></li>`)
		.join("");
	const notes = {
		server_approve: __("Approve only if each fingerprint matches the one shown on that site's settings page."),
		server_revoke: __("Revoked sites are refused at once. To let one back in, reset it and approve it again."),
		server_reset: __("The site's key is forgotten. It must connect and be approved again."),
		server_resync: __("On its next sync, each site sends all its documents again. Nothing stored here is deleted."),
	};
	const args = { rows: rows.map((r) => r.name) };
	if (method === "server_approve") {
		// Send the fingerprints shown above, so the server refuses a key that changed since then.
		args.fingerprints = Object.fromEntries(rows.map((r) => [r.name, r.fingerprint || ""]));
	}
	frappe.confirm(`<p>${label}:</p><ul>${lines}</ul><p>${notes[method]}</p>`, () => {
		run(frm, method, args);
	});
}

function run(frm, method, args) {
	if (frm.is_dirty()) {
		frappe.msgprint(__("Save the settings first."));
		return Promise.resolve();
	}
	return frappe
		.call({ method: `${ADMIN}.${method}`, args: args || {}, freeze: true })
		.then((r) => {
			frm.reload_doc();
			return r.message;
		});
}
