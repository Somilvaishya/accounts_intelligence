"""Every table of a filed GSTR-3B, read from what the portal sent (GSTN's RETSUM JSON, kept as received in the GST
Period record's filed_json) or from the Table 4 typed by hand (round 1).

	3.1a-e  sup_details.{osup_det, osup_zero, osup_nil_exmp, isup_rev, osup_nongst}: txval and tax per head
	3.1.1   eco_dtls.{eco_sup (i), eco_reg_sup (ii)}
	3.2     inter_sup.{unreg_details, comp_details, uin_details}: [{pos, txval, iamt}]
	4       itc_elg (tieout.parse_filed)
	5       inward_sup.isup_details: [{ty GST | NONGST, inter, intra}]
	5.1     intr_ltfee.{intr_details, ltfee_details}
	6.1     tx_pmt: tax payable per kind (tx_py, trans_typ 30002 other than reverse charge, 30003 reverse charge),
	        paid in cash (pdcash: tax ipd cpd spd cspd, interest i_intrpd c_intrpd s_intrpd cs_intrpd, late fee
	        c_lfeepd s_lfeepd) and paid with credit (pditc: i_pdi i_pdc i_pds c_pdi c_pdc s_pdi s_pds cs_pdcs, each
	        <head of the tax paid>_pd<credit head used>), read as {credit head: {head of the tax it paid}}

Each section is looked for at any depth of what was received. GSTN's documented keys for 5.1 and 6.1 are not in
India Compliance's code, so they are read defensively: a table that is not there, or holds anything but numbers
where numbers belong, is None (unreadable), never zero, and does not stop the other tables being read. A line
missing inside a section that is there is an empty line (zero), as GSTN leaves empty lines out. GSTN leaves empty
sections out too (B4: Delhi's October 2026 return has no eco_dtls and no inward_sup), so 3.1.1, 3.2 and 5 (keys
India Compliance's own report uses) absent from a return whose 3.1 (sup_details) is there are nil. 3.1 itself is in
every GSTR-3B filed on the portal: a payload without it is not the whole return (a partial RETSUM, or a Table 4 typed
by hand alone), so 3.1 cannot be read and nothing else is taken as nil. A section that is there and holds anything but
numbers stays unreadable.
"""

import json

from frappe.utils import flt

from accounts_intelligence.gst import tieout
from accounts_intelligence.gst.liability import GSTN_HEADS, HEADS, add, zero

TABLES = ("3.1a", "3.1b", "3.1c", "3.1d", "3.1e", "3.1.1", "3.2", "4", "5", "5.1", "6.1")
ROWS_31 = {"3.1a": "osup_det", "3.1b": "osup_zero", "3.1c": "osup_nil_exmp", "3.1d": "isup_rev", "3.1e": "osup_nongst"}
TAXABLE_ONLY = frozenset({"3.1c", "3.1e"})
CATEGORIES_32 = {"unreg": "unreg_details", "comp": "comp_details", "uin": "uin_details"}
KINDS_5 = {"GST": "gst", "NONGST": "nongst"}
# GSTN's transaction types of a GSTR-3B liability
TRANS_TYPES = {"30002": "other", "30003": "rcm"}
CASH_TAX = {"ipd": "igst", "cpd": "cgst", "spd": "sgst", "cspd": "cess"}
CASH_INTEREST = {"i_intrpd": "igst", "c_intrpd": "cgst", "s_intrpd": "sgst", "cs_intrpd": "cess"}
CASH_LATE_FEE = {"c_lfeepd": "cgst", "s_lfeepd": "sgst"}
# credit used: GSTN's key is <head of the tax paid>_pd<credit head used> (i_pdc: IGST paid with CGST credit, c_pdi:
# CGST paid with IGST credit); read as (credit head, head of the tax it paid). The keys follow section 49(5): IGST
# tax takes any credit, CGST tax IGST or CGST credit, SGST tax IGST or SGST credit, cess only cess credit.
CREDIT_USED = {
	"i_pdi": ("igst", "igst"), "i_pdc": ("cgst", "igst"), "i_pds": ("sgst", "igst"),
	"c_pdi": ("igst", "cgst"), "c_pdc": ("cgst", "cgst"),
	"s_pdi": ("igst", "sgst"), "s_pds": ("sgst", "sgst"),
	"cs_pdcs": ("cess", "cess"),
}  # fmt: skip
CREDIT_CELLS = frozenset(CREDIT_USED.values())  # the (credit head, head of the tax paid) a return can have
HAND_TABLES = ("5.1", "6.1")
DEPTH = 6
# sections of a GSTR-3B RETSUM; those GSTN leaves out when empty are nil when absent beside a 3.1 (B4). 3.1
# (sup_details) is never left out of a return filed on the portal: absent, it cannot be read (fresh review 2026-12-13)
SECTIONS = ("sup_details", "eco_dtls", "inter_sup", "itc_elg", "inward_sup", "intr_ltfee", "tx_pmt")
WHOLE_RETURN = "sup_details"
NIL_WHEN_ABSENT = frozenset({"eco_dtls", "inter_sup", "inward_sup"})


class Unreadable(Exception):
	pass


def _num(value) -> float:
	"""A figure: a number or a numeric text; absent is zero; anything else cannot be read."""
	if value is None:
		return 0.0
	if isinstance(value, bool):
		raise Unreadable
	if isinstance(value, int | float):
		return flt(value, 2)
	if isinstance(value, str):
		try:
			return flt(float(value.strip()), 2)
		except ValueError:
			raise Unreadable from None
	raise Unreadable


def _find(data, key, depth=0):
	"""The value of key, looked for at any depth (a level's own keys before the levels under it); None if absent."""
	if depth > DEPTH:
		return None
	if isinstance(data, dict):
		if key in data:
			return data[key]
		values = data.values()
	elif isinstance(data, list):
		values = data
	else:
		return None
	for value in values:
		found = _find(value, key, depth + 1)
		if found is not None:
			return found
	return None


def _dict(value) -> dict:
	"""A line of a section: absent is empty, anything but an object cannot be read."""
	if value is None:
		return {}
	if not isinstance(value, dict):
		raise Unreadable
	return value


def _list(value) -> list:
	if value is None:
		return []
	if not isinstance(value, list):
		raise Unreadable
	return value


def _heads(row: dict) -> dict:
	return {ours: _num(row.get(theirs)) for theirs, ours in GSTN_HEADS.items()}


def _taxable_heads(row: dict, heads: bool = True) -> dict:
	return {"taxable": _num(row.get("txval")), **(_heads(row) if heads else zero())}


def _table(fn, *args):
	try:
		return fn(*args)
	except Unreadable:
		return None


# Tables ------------------------------------------------------------------------------------------------------
def _31(sup, table):
	return _taxable_heads(_dict(sup.get(ROWS_31[table])), heads=table not in TAXABLE_ONLY)


def _311(eco):
	return {
		"i": _taxable_heads(_dict(eco.get("eco_sup"))),
		"ii": _taxable_heads(_dict(eco.get("eco_reg_sup")), heads=False),
	}


def _pos(value) -> str:
	if not isinstance(value, str | int) or isinstance(value, bool):
		raise Unreadable
	text = str(value).strip().split("-")[0]
	return text.zfill(2) if text.isdigit() else text


def _32(inter):
	result = {}
	for category, key in CATEGORIES_32.items():
		rows = []
		for row in _list(inter.get(key)):
			if not isinstance(row, dict):
				raise Unreadable
			rows.append({"pos": _pos(row.get("pos")), "taxable": _num(row.get("txval")), "igst": _num(row.get("iamt"))})
		result[category] = rows
	return result


def _5(inward):
	result = {kind: {"inter": 0.0, "intra": 0.0} for kind in KINDS_5.values()}
	for row in _list(inward.get("isup_details")):
		row = _dict(row)
		kind = KINDS_5.get(row.get("ty"))
		if not kind:
			raise Unreadable
		for side in ("inter", "intra"):
			result[kind][side] = flt(result[kind][side] + _num(row.get(side)), 2)
	return result


def _51(fees):
	return {"interest": _heads(_dict(fees.get("intr_details"))), "late_fee": _heads(_dict(fees.get("ltfee_details")))}


def _rows(value) -> list[dict]:
	"""A 6.1 block: one row or a list of rows; not there at all cannot be read."""
	if value is None:
		raise Unreadable
	rows = [value] if isinstance(value, dict) else _list(value)
	if not rows or not all(isinstance(row, dict) for row in rows):
		raise Unreadable
	return rows


def _liability_heads(row) -> dict:
	"""Tax payable per head: each head as {tx, intr, fee} (GSTN), a plain figure, or flat iamt / camt / ..."""
	result = {}
	flat = {ours: theirs for theirs, ours in GSTN_HEADS.items()}
	for head in HEADS:
		value = row.get(head)
		if isinstance(value, dict):
			result[head] = _num(value.get("tx"))
		elif value is not None:
			result[head] = _num(value)
		else:
			result[head] = _num(row.get(flat[head]))
	return result


def _61(payment):
	liability = {"other": zero(), "rcm": zero()}
	for row in _rows(_find(payment, "tx_py")):
		kind = TRANS_TYPES.get(str(row.get("trans_typ")).strip())
		if not kind:
			raise Unreadable
		add(liability[kind], _liability_heads(row))
	cash = {"tax": zero(), "interest": zero(), "late_fee": zero()}
	for row in _rows(_find(payment, "pdcash")):
		for part, keys in (("tax", CASH_TAX), ("interest", CASH_INTEREST), ("late_fee", CASH_LATE_FEE)):
			add(cash[part], {head: _num(row.get(key)) for key, head in keys.items()})
	itc = {head: zero() for head in HEADS}
	for row in _rows(_find(payment, "pditc")):
		for key, (credit, paid) in CREDIT_USED.items():
			itc[credit][paid] = flt(itc[credit][paid] + _num(row.get(key)), 2)
	return {"liability": liability, "cash": cash, "itc": itc}


def _section(data, key, fn, *args):
	"""fn(section, *args) when the section is an object (6.1: an object or a list); a section GSTN leaves out when
	empty, absent beside a 3.1 (the whole return), is read as an empty one (nil); else None."""
	section = _find(data, key)
	if section is None and key in NIL_WHEN_ABSENT and isinstance(_find(data, WHOLE_RETURN), dict):
		section = {}
	if not isinstance(section, dict) and not (key == "tx_pmt" and isinstance(section, list)):
		return None
	return _table(fn, section, *args)


def _readable(data) -> bool:
	"""The payload holds a GSTR-3B from the portal: one of its known sections other than Table 4 is there (Table 4 alone
	is a Table 4 typed by hand, tieout.to_gstn; an empty section may be left out by GSTN)."""
	return any(_find(data, key) is not None for key in SECTIONS if key != "itc_elg")


def parse(raw) -> dict:
	"""{table: figures | None} of a filed GSTR-3B (see the module's docstring for each table's shape)."""
	if isinstance(raw, str):
		try:
			raw = json.loads(raw)
		except ValueError:
			raw = None
	if not isinstance(raw, dict | list):
		return dict.fromkeys(TABLES)
	if not _readable(raw):
		return {**dict.fromkeys(TABLES), "4": tieout.parse_filed(raw)}
	result = {table: _section(raw, "sup_details", _31, table) for table in ROWS_31}
	result["3.1.1"] = _section(raw, "eco_dtls", _311)
	result["3.2"] = _section(raw, "inter_sup", _32)
	result["4"] = tieout.parse_filed(raw)
	result["5"] = _section(raw, "inward_sup", _5)
	result["5.1"] = _section(raw, "intr_ltfee", _51)
	result["6.1"] = _section(raw, "tx_pmt", _61)
	return result


# Typed by hand -----------------------------------------------------------------------------------------------
def hand_heads(value) -> dict:
	"""Heads typed by hand: every head a number (absent is zero); anything else cannot be read."""
	return {head: _num(_dict(value).get(head)) for head in HEADS}


def hand_table(table: str, value) -> dict:
	"""Table 5.1 ({interest, late_fee}) or 6.1 ({liability: {other, rcm}, cash: {tax, interest, late_fee}, itc:
	{credit head: heads}}) typed from the filed return, checked and in the parsed shape. Raises Unreadable."""
	value = _dict(value)
	if table == "5.1":
		return {"interest": hand_heads(value.get("interest")), "late_fee": hand_heads(value.get("late_fee"))}
	if table == "6.1":
		liability, cash, itc = _dict(value.get("liability")), _dict(value.get("cash")), _dict(value.get("itc"))
		return {
			"liability": {kind: hand_heads(liability.get(kind)) for kind in ("other", "rcm")},
			"cash": {part: hand_heads(cash.get(part)) for part in ("tax", "interest", "late_fee")},
			"itc": {head: hand_heads(itc.get(head)) for head in HEADS},
		}
	raise Unreadable


def credit_not_allowed(itc: dict) -> list[tuple[str, str]]:
	"""(credit head, head of the tax paid) of 6.1's credit used that no return can have (section 49(5): CGST credit
	never pays SGST tax nor SGST credit CGST tax, cess credit only cess), where a figure is typed."""
	return [(credit, tax) for credit in HEADS for tax in HEADS
			if (credit, tax) not in CREDIT_CELLS and flt((itc.get(credit) or {}).get(tax))]  # fmt: skip


def with_hand(parsed: dict, hand: dict | None) -> dict:
	"""The parsed tables with 5.1 / 6.1 typed by hand filling only those the portal's data could not give."""
	merged = dict(parsed)
	for table in HAND_TABLES:
		if merged.get(table) is None and (hand or {}).get(table) is not None:
			merged[table] = hand[table]
	return merged
