"""One-line titles of every issue code (round 3, B4): what a code means, wherever a page shows one (boot.codes)."""

from accounts_intelligence.gst import missing

TITLES = {
	# ITC claims (red.py, tieout)
	"R1": "Claimed, but rejected in IMS",
	"R2": "Claimed, but pending in IMS",
	"R3": "Claimed, but in no GSTR-2B",
	"R4": "Claimed before it reached GSTR-2B",
	"R5": "In a filed period's GSTR-2B, not claimed",
	"R6": "In GSTR-2B with no bill",
	"R7": "IMS action not uploaded",
	"R8": "Still No Action in IMS after GSTR-2B",
	"R9": "Claimed amount differs from GSTR-2B",
	"R10": "Claimed, but GSTR-2B says ITC not available",
	"R11": "Credit note: declared ITC reduction does not fit the claim",
	"R12": "Claimed bill cancelled",
	"R13": "Filed GSTR-3B Table 4 does not tie to the register",
	"R14": "Books changed after the period was locked",
	"R15": "Unclaimed bill near or past its Section 16(4) limit",
	"R16": "ITC Claim Period changed outside the register",
	"R17": "GSTR-2B documents downloaded differ from GSTR-2B's own summary",
	# sales and GSTR-1
	"S1": "Document differs between books and filed GSTR-1",
	"S2": "Sales books changed after GSTR-1 was filed",
	"S3": "GSTR-1 tax differs from GSTR-3B 3.1",
	"S4": "GSTR-1 not filed by its due date, or filed late",
	"E1": "E-invoice (IRN) missing",
	"E2": "E-invoice failed or cancellation pending",
	"E3": "Cancelled invoice with a live IRN",
	"E4": "E-way bill missing",
	"E5": "Cancelled invoice with a live e-way bill",
	"H1": "HSN code missing or too short",
	"H2": "HSN code not in the HSN master",
	"H3": "HSN summary filed differs from the books",
	# liability
	"L1": "Filed GSTR-3B table differs from the books",
	"L2": "RCM credit taken ahead of RCM tax paid",
	"L3": "Interest due is more than interest paid",
	"L4": "Late fee due is more than late fee paid",
	"L5": "Credit ledger differs from the books' input tax",
	"L6": "Output tax left in the books after the set-off",
	"L7": "Rule 86B: less than 1% of output tax paid in cash",
	# GST role accounts (liability/roles.py)
	"L8": "Credit ledger accounts differ from the credit ledger rebuilt from the returns",
	"L9": "Unclaimed ITC accounts differ from the register's unclaimed ITC",
	"L10": "Tax payable accounts differ from 6.1 tax paid in cash",
	"L11": "GST suspense account not nil",
	# GSTR-3B Table 4 row by row (liability/gstr3b.py, P2-2) and GSTN's auto-populated GSTR-3B (liability/autoliab.py)
	"L12": "Filed GSTR-3B Table 4 row differs from the books (4(A)(1)-(4), 4(B)(1), 4(D)(1))",
	"L13": "Filed GSTR-3B 4(A)(1), 4(A)(4) or 4(D)(2) differs from GSTR-2B",
	"L14": "4(D)(1) reclaim beyond the ECRS balance (the opening entered and the returns since)",
	"L15": "Books' GSTR-3B liability differs from GSTN's auto-populated liability (GSTR-1 / 1A): correct it through GSTR-1A before filing",
	"L16": "Books' GSTR-3B ITC differs from GSTN's auto-populated ITC (GSTR-2B)",
	# notice risk (gst/notice_risk.py, P2-6)
	"N1": "DRC-01B notice risk (Rule 88C): GSTR-1 tax above GSTR-3B tax",
	"N2": "DRC-01C notice risk (Rule 88D): GSTR-3B ITC above GSTR-2B",
	# law checks (round 6, law.py)
	"B1": "Section 17(5): bill may carry blocked credit",
	"B2": "Supplier credit note pending in IMS: ITC to reduce",
	"B3": "Internal non-GST transfer between two GSTINs: a supply that needs GST",
	# reversals
	"V1": "Rule 37: unpaid after 180 days, credit not reversed",
	"V2": "Rule 37: credit reclaimed while still unpaid",
	"V3": "Rule 37A: supplier's GSTR-3B not filed, credit not reversed",
	"V4": "Rules 42/43: common credit reversal not as required",
	"V5": "Section 17(5) / Rule 38 reversal booked as Others: 4(B)(2), not 4(B)(1)",
	# other returns and suppliers
	"J1": "Inputs at a job worker for over a year",
	"J2": "Capital goods at a job worker for over three years",
	"J3": "ITC-04 not marked filed after its due date",
	"I1": "ISD credit received and not distributed",
	"I2": "ISD credit in GSTR-2B with no ISD invoice booked",
	"I3": "Common input service received at a regular GSTIN, not through the ISD",
	"T1": "TDS / TCS credit on the portal differs from the books",
	"T2": "E-commerce sales with no TCS credit",
	"T3": "E-commerce: operator's GSTR-8 differs from GSTR-1 Table 14(a)",
	"A1": "Bill from a supplier whose GSTIN was cancelled",
	"A2": "Bill not in the supplier's GSTR-1",
	"A3": "Supplier's GSTR-3B not filed",
	# annual
	"Y1": "GSTR-9 table differs from the year's returns",
	"Y2": "GSTR-9C: books and GSTR-9 not reconciled",
	# missing data: missing.LABELS (next actions sum items up with the same words)
	**missing.LABELS,
}
