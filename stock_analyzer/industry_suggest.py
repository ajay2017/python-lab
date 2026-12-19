"""Yahoo-industry -> curated-sector SUGGESTION table (SectorSetInApp, C0;
docs/plans/sector-set-in-app.md).

A suggestion only pre-fills the sector dropdown on 🩺 System Trust ⑦ and the
📒 Log Trade prompt; nothing is ever applied without the owner pressing Set.
A wrong pre-fill could still nudge a name into the wrong bucket for the 35%
sector cap and the macro sector checks, so the table is deliberately narrow.

Rule (owner 2026-12-19): a Yahoo industry suggests a sector only when every
``portfolio.TICKER_SECTORS`` name with that industry sits in ONE curated
sector, EXCEPT industries backed only by a single name the owner classified
against its industry on purpose. Built from a read-only probe of Yahoo
``sector`` / ``industry`` for all 230 mapped names on 2026-12-19 (69
industries; table in the plan doc's appendix).

Left out on purpose (no suggestion, the dropdown starts blank):
  split across sectors on the map: Software - Application, Software -
    Infrastructure, Computer Hardware, Internet Content & Information,
    Aerospace & Defense, Utilities - Regulated Electric;
  owner-exception single names (owner 2026-12-19): Advertising Agencies (APP,
    AI & Data for its ad engine), Electrical Equipment & Parts (BE, Clean
    Energy), Gambling (DKNG, Consumer Tech as online betting), Auto Parts
    (ORLY, a parts retailer), Uranium (CCJ, an ambiguous owner call).
  Kept although single-name (owner 2026-12-19): Lodging -> Consumer Tech (MAR;
    the owner's travel-and-hospitality ruling applies to any hotel chain).
Any industry not listed (Yahoo has many more) gets no suggestion.

Pure: no streamlit, no db, no network. A test pins every value to
``sector_vocab.CURATED_SECTORS`` and every evidence ticker to that same
sector in ``TICKER_SECTORS``, so a later re-curation that breaks a row fails
the suite instead of leaving a stale suggestion.
"""
from __future__ import annotations

# industry (lower-cased, stripped) -> (suggested curated sector, mapped names
# with that Yahoo industry on 2026-12-19, all in that sector).
_TABLE: dict = {
    'airlines': ('Industrials', ('CPA',)),
    'apparel retail': ('Consumer Staples & Retail', ('LULU', 'ROST', 'TJX',)),
    'asset management': ('Financials', ('APO', 'BLK', 'BX', 'KKR',)),
    'auto manufacturers': ('EV & Auto', ('F', 'GM', 'RACE', 'RIVN', 'TM', 'TSLA',)),
    'banks - diversified': ('Financials', ('BAC', 'C', 'JPM', 'WFC',)),
    'banks - regional': ('Financials', ('PNC', 'USB', 'WAL',)),
    'biotechnology': ('Healthcare', ('MRNA', 'REGN', 'VRTX',)),
    'capital markets': ('Financials', ('GS', 'HOOD', 'MS', 'SCHW',)),
    'chemicals': ('Materials', ('DOW',)),
    'communication equipment': ('Enterprise Tech', ('CSCO', 'HPE',)),
    'conglomerates': ('Industrials', ('HON', 'MMM',)),
    'consumer electronics': ('Consumer Tech', ('AAPL',)),
    'copper': ('Materials', ('FCX',)),
    'credit services': ('Financials', ('AXP', 'COF', 'ENVA', 'MA', 'PYPL', 'V',)),
    'diagnostics & research': ('Healthcare', ('DHR', 'TMO',)),
    'discount stores': ('Consumer Staples & Retail', ('COST', 'DG', 'DLTR', 'TGT', 'WMT',)),
    'drug manufacturers - general': ('Healthcare', ('ABBV', 'AMGN', 'BIIB', 'BMY', 'GILD', 'JNJ', 'LLY', 'MRK', 'NVO', 'PFE',)),
    'drug manufacturers - specialty & generic': ('Healthcare', ('HIMS',)),
    'electronic gaming & multimedia': ('Consumer Tech', ('RBLX',)),
    'engineering & construction': ('Industrials', ('PWR',)),
    'entertainment': ('Consumer Tech', ('DIS', 'NFLX', 'ROKU', 'WBD',)),
    'farm & heavy construction machinery': ('Industrials', ('CAT', 'DE',)),
    'financial data & stock exchanges': ('Financials', ('CME', 'COIN', 'ICE', 'SPGI',)),
    'footwear & accessories': ('Consumer Staples & Retail', ('DECK', 'NKE', 'ONON',)),
    'gold': ('Materials', ('NEM',)),
    'grocery stores': ('Consumer Staples & Retail', ('KR',)),
    'healthcare plans': ('Healthcare', ('CVS', 'UNH',)),
    'home improvement retail': ('Consumer Staples & Retail', ('HD', 'LOW',)),
    'information technology services': ('Enterprise Tech', ('ACN', 'IBM',)),
    'integrated freight & logistics': ('Industrials', ('FDX', 'UPS',)),
    'internet retail': ('Consumer Tech', ('AMZN', 'BABA', 'DASH', 'EBAY', 'JD', 'MELI', 'PDD', 'SE',)),
    'lodging': ('Consumer Tech', ('MAR',)),
    'medical care facilities': ('Healthcare', ('HCA',)),
    'medical devices': ('Healthcare', ('ABT', 'BSX', 'MDT', 'SYK',)),
    'medical instruments & supplies': ('Healthcare', ('ISRG',)),
    'oil & gas e&p': ('Energy', ('COP', 'EOG', 'OXY',)),
    'oil & gas equipment & services': ('Energy', ('SLB',)),
    'oil & gas integrated': ('Energy', ('CVX', 'XOM',)),
    'oil & gas midstream': ('Energy', ('KMI', 'WMB',)),
    'oil & gas refining & marketing': ('Energy', ('MPC', 'PSX', 'VLO',)),
    'reit - industrial': ('Real Estate', ('PLD',)),
    'reit - retail': ('Real Estate', ('O', 'SPG',)),
    'reit - specialty': ('Real Estate', ('AMT', 'EQIX',)),
    'railroads': ('Industrials', ('UNP',)),
    'real estate services': ('Real Estate', ('CSGP',)),
    'restaurants': ('Consumer Staples & Retail', ('CMG', 'MCD', 'SBUX',)),
    'semiconductor equipment & materials': ('Semiconductors', ('AMAT', 'ASML', 'KLAC', 'LRCX', 'TER',)),
    'semiconductors': ('Semiconductors', ('000660.KS', 'ADI', 'AMD', 'ARM', 'AVGO', 'INTC', 'MCHP', 'MPWR', 'MRVL', 'MU', 'NVDA', 'NXPI', 'ON', 'QCOM', 'SWKS', 'TXN', 'WOLF',)),
    'solar': ('Clean Energy', ('ENPH', 'FSLR',)),
    'specialty chemicals': ('Materials', ('ALB', 'APD', 'LIN',)),
    'specialty industrial machinery': ('Industrials', ('EMR', 'ETN', 'GEV', 'ITW', 'PH',)),
    'specialty retail': ('Consumer Staples & Retail', ('ULTA',)),
    'steel': ('Materials', ('NUE',)),
    'telecom services': ('Communications', ('CMCSA', 'T', 'TMUS', 'VZ',)),
    'tobacco': ('Consumer Staples & Retail', ('PM',)),
    'travel services': ('Consumer Tech', ('ABNB', 'BKNG',)),
    'utilities - independent power producers': ('Utilities', ('CEG', 'VST',)),
    'utilities - renewable': ('Clean Energy', ('BEP',)),
}

INDUSTRY_TO_SECTOR: dict = {k: v[0] for k, v in _TABLE.items()}
EVIDENCE: dict = {k: v[1] for k, v in _TABLE.items()}

# Industries deliberately given no suggestion (see the module docstring); a
# test keeps them out of the table.
NO_SUGGESTION: frozenset = frozenset({
    "software - application",
    "software - infrastructure",
    "computer hardware",
    "internet content & information",
    "aerospace & defense",
    "utilities - regulated electric",
    "advertising agencies",
    "electrical equipment & parts",
    "gambling",
    "auto parts",
    "uranium",
})


def suggest(industry) -> "str | None":
    """Curated sector to pre-fill for a Yahoo ``industry`` label, or None.

    Case/space-insensitive. None for None / blank / any industry not in the
    table (including every NO_SUGGESTION industry)."""
    if industry is None:
        return None
    key = str(industry).strip().lower()
    if not key:
        return None
    return INDUSTRY_TO_SECTOR.get(key)
