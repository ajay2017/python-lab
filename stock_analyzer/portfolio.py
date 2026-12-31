import math
import pandas as pd
import numbers
import numpy as np

from stock_analyzer.constants import COMPOSITE_BUY, COMPOSITE_SELL, DIVERSIFY_SCAN_CAP, UNCLASSIFIED_SECTOR, SINGLE_NAME_CEILING, SINGLE_NAME_TRIM_TRIGGER, SECTOR_CEILING, SECTOR_REDUCE_TRIGGER, ATR_STOP_MULT, GAP_TO_STOP_ROUND_DECIMALS, CORR_HIGH_PAIRS_THRESHOLD, CORR_DANGER_PAIRS_THRESHOLD, APPROACHING_STOP_GAP_PCT, ALERT_PNL_PROFIT_TAKE_PCT, ALERT_PNL_STOP_LOSS_PCT, REBALANCE_ADD_MIN_SCORE, REBALANCE_ADD_UNDERSIZED_PCT, REBALANCE_REVIEW_GAP_PCT, DIVERSIFY_REDUCE_HIGH_URGENCY_PCT, DIVERSIFY_ADD_SKIP_PCT, DIVERSIFY_ADD_TARGET_PCT, PT_TARGET_LOOKBACK_DAYS, STOP_RATCHET_LEVELS, EARNINGS_IMMINENT_DAYS, EARNINGS_CRITICAL_DAYS, REDEPLOY_CORR_DIVERSIFIER_MAX, REDEPLOY_CORR_CORRELATED_MIN, CORR_MIN_OBS_TRUSTED, BETA_MIN_RETURNS
from stock_analyzer.constants import SECTOR_ELEVATED, SECTOR_TRIM_TRIGGER
from stock_analyzer import concentration_band as _concentration_band
from stock_analyzer.earnings_advisor import _today_et
from stock_analyzer import asset_type
from stock_analyzer import owner_sectors
from stock_analyzer import revision_flag as _revision_flag
from stock_analyzer import trim_sizing as _trim_sizing
from stock_analyzer import concentration_trim   # A4 C3a-ii: the shared single-name trim rule
from stock_analyzer import report_day as _report_day   # #25: report-day earnings wording
from stock_analyzer import market_time as _market_time
from stock_analyzer import stop_breach_timing
from stock_analyzer import stop_proximity as _stop_proximity   # R7 C1: the at-risk band, decided once
from stock_analyzer import risk_window as _risk_window
from stock_analyzer import corr_window
from stock_analyzer.pillar_availability import unmeasured_pillars, verdict_basis
from stock_analyzer.sector_vocab import is_not_a_sector as _is_not_a_sector, to_curated as _to_curated_sector


def _safe_float(val, default: float = 0.0) -> float:
    """Convert val to float, returning default for None/NaN/empty-string."""
    if val is None:
        return default
    try:
        f = float(val)
        return default if math.isnan(f) else f
    except (TypeError, ValueError):
        return default


def _num_or_none(val):
    """float(val), or None when val is missing / NaN / non-numeric / infinite."""
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


TICKER_SECTORS = {
    "AVGO": "Semiconductors", "NVDA": "Semiconductors", "AMD": "Semiconductors",
    "MU": "Semiconductors", "QCOM": "Semiconductors", "INTC": "Semiconductors",
    "AMAT": "Semiconductors", "ASML": "Semiconductors", "TXN": "Semiconductors",
    # MRVL added 2026-08-16: it is HELD, and without an entry it fell back to
    # the raw provider string "Technology" — unknown to both _SECTOR_IMPACT and
    # RATE_SENSITIVITY, so it was invisible to the held-side macro exposure math
    # and showed a fabricated "+0.00" rate score. Deliberately NOT added to
    # scanner.SECTOR_UNIVERSE (that would re-add semiconductor concentration);
    # being held and being scanned are separate questions.
    "LRCX": "Semiconductors", "MRVL": "Semiconductors",
    # ADI/KLAC/NXPI/MCHP/ON/TER/SWKS/MPWR/ARM/SMCI/WOLF added 2026-09-01: all
    # 11 are in discovery_universe.DISCOVERY_UNIVERSE["Semiconductors"] (the
    # Movers scan universe) and had no entry here, so a Movers-sourced pick in
    # any of them fell back to the raw provider GICS string (commonly
    # "Technology") — unknown to _SECTOR_IMPACT/RATE_SENSITIVITY, so a
    # semis-blocking macro event (CPI/NFP/Fed) could never suppress it via the
    # Movers path even though a curated name like AMD correctly would be. Same
    # class as the BA (F-240) and F/GM (F-242) gaps above.
    "ADI": "Semiconductors", "KLAC": "Semiconductors", "NXPI": "Semiconductors",
    "MCHP": "Semiconductors", "ON": "Semiconductors", "TER": "Semiconductors",
    "SWKS": "Semiconductors", "MPWR": "Semiconductors", "ARM": "Semiconductors",
    "SMCI": "Semiconductors", "WOLF": "Semiconductors",
    "AAPL": "Consumer Tech", "AMZN": "Consumer Tech", "NFLX": "Consumer Tech",
    "SHOP": "Consumer Tech", "UBER": "Consumer Tech", "ABNB": "Consumer Tech",
    "BKNG": "Consumer Tech",
    "TSLA": "EV & Auto", "ENPH": "Clean Energy", "FSLR": "Clean Energy",
    "NEE": "Clean Energy", "BEP": "Clean Energy",
    # BE (fuel cells, $67.7B) added 2026-08-17 with the roster re-seed.
    # NOT adding DUK/SO/D/AEP here: they are regulated utilities, and mapping
    # them onto the "Clean Energy" label would mis-route earnings_advisor's
    # sector watch-list, SECTOR_ETF's benchmark and stress_test's shock
    # magnitudes, all of which key on that same string. Utilities need their
    # own sector, not a borrowed label.
    "BE": "Clean Energy",
    # F/GM had NO entry until 2026-08-17 despite being names the app can
    # SUGGEST YOU BUY — a bought suggestion would have fallen back to the raw
    # provider GICS string ("Consumer Cyclical"), unknown to _SECTOR_IMPACT and
    # RATE_SENSITIVITY. Same class as the BA/MRVL gaps. A test now forbids it.
    "F": "EV & Auto", "GM": "EV & Auto",
    "TM": "EV & Auto", "RACE": "EV & Auto",
    "CSCO": "Enterprise Tech", "ACN": "Enterprise Tech",
    "CRWD": "Cybersecurity", "NET": "Cybersecurity", "PANW": "Cybersecurity",
    "ZS": "Cybersecurity", "FTNT": "Cybersecurity", "OKTA": "Cybersecurity", "S": "Cybersecurity",
    "DELL": "Enterprise Tech", "ORCL": "Enterprise Tech", "IBM": "Enterprise Tech",
    "HPE": "Enterprise Tech", "SAP": "Enterprise Tech",
    # WDAY/ZM/DOCU/DBX/INTU/BILL added 2026-09-01: all 6 are in the
    # discovery_universe "Software & Cloud" bucket (Movers scan net) with no
    # entry here, same raw-GICS-shadow class as the Financials/Semiconductors
    # fixes above. Classified as mature enterprise-SaaS utilities alongside
    # ORCL/SAP/IBM (not the higher-growth AI & Cloud cluster below).
    # INTU/BILL specifically: software vendors serving financial workflows,
    # not financial institutions themselves — classified by what they ARE,
    # not who they serve (confirmed with the user, distinct from the
    # payments/crypto XYZ/COIN -> Financials precedent).
    "WDAY": "Enterprise Tech", "ZM": "Enterprise Tech", "DOCU": "Enterprise Tech",
    "DBX": "Enterprise Tech", "INTU": "Enterprise Tech", "BILL": "Enterprise Tech",
    "PLTR": "AI & Data", "AI": "AI & Data", "MDB": "AI & Data", "SNOW": "AI & Data",
    "PATH": "AI & Data", "IONQ": "AI & Data",
    # ANT (Anthropic, AI frontier lab) added 2026-11-22: HELD since its IPO
    # (2026-11-19) with no entry, so it resolved to "Other" (the Saturday
    # data-quality email, owner-confirmed on Portfolio Overview), which
    # skips the sector ceiling and the macro sector gate for it. AI & Data,
    # not AI & Cloud, by owner choice: pure-play AI software, and it shares
    # the sector ceiling with SNOW (the stricter grouping). Not added to the
    # scan universe.
    "ANT": "AI & Data",
    # Data / observability / search infra — same correlated cluster as SNOW/MDB.
    "ESTC": "AI & Data", "GTLB": "AI & Data",   # CFLT removed 2026-08-16 (delisted)
    # U/APP added 2026-09-01, same Software & Cloud gap as above. Both
    # classified AI & Data rather than Enterprise Tech/Consumer Tech: each
    # company's own investment thesis is its AI/data engine specifically
    # (Unity's ad-monetization ML stack; AppLovin's AXON ad-optimization
    # engine), not the underlying game-engine/ad-network business itself —
    # confirmed with the user.
    "U": "AI & Data", "APP": "AI & Data",
    "MSFT": "AI & Cloud", "GOOGL": "AI & Cloud", "META": "AI & Cloud",
    "CRM": "AI & Cloud", "NOW": "AI & Cloud", "DDOG": "AI & Cloud",
    # ADBE/TEAM/HUBS/TWLO added 2026-09-01, same Software & Cloud gap as
    # above. Classified alongside CRM/NOW/DDOG as higher-growth cloud
    # platforms with a real AI narrative (Adobe Firefly, Atlassian
    # Intelligence, HubSpot Breeze, Twilio's AI-driven CPaaS) rather than the
    # mature Enterprise Tech utilities above — confirmed with the user.
    "ADBE": "AI & Cloud", "TEAM": "AI & Cloud", "HUBS": "AI & Cloud",
    "TWLO": "AI & Cloud",
    # GOOG added 2026-09-23 (Phase 3 C3, data-foundation-strategy.md): same
    # company as GOOGL (already AI & Cloud), just a different share class --
    # GOOG sits in discovery_universe with no entry here, so a Movers-sourced
    # pick in it fell back to the raw provider GICS string, invisible to
    # _SECTOR_IMPACT/RATE_SENSITIVITY. Same class as the 2026-09-01/09-02 fixes.
    "GOOG": "AI & Cloud",
    # Consumer-internet / social-advertising names — map to Consumer Tech so they
    # don't fall through to the "Other" catch-all and inflate a phantom breach.
    "PINS": "Consumer Tech", "SPOT": "Consumer Tech", "DASH": "Consumer Tech",
    "DIS": "Consumer Tech", "SNAP": "Consumer Tech",
    # RBLX/ROKU/EBAY/SE/MELI/BABA/PDD/JD/WBD added 2026-09-01: all 9 are in
    # the discovery_universe "Internet & Media" bucket (Movers scan net) with
    # no entry here, same raw-GICS-shadow class as the Financials/
    # Semiconductors/Software & Cloud fixes above. SE/MELI/BABA/PDD/JD are
    # international e-commerce platforms grouped with AMZN/SHOP/EBAY rather
    # than given separate country-risk treatment — conservative by
    # construction, since it means MORE suppression under a US macro event,
    # not less. WBD classified alongside DIS/NFLX (growth/content-driven
    # media, no dividend) rather than Communications — confirmed with the
    # user, distinct from CMCSA below.
    "RBLX": "Consumer Tech", "ROKU": "Consumer Tech", "EBAY": "Consumer Tech",
    "SE": "Consumer Tech", "MELI": "Consumer Tech", "BABA": "Consumer Tech",
    "PDD": "Consumer Tech", "JD": "Consumer Tech", "WBD": "Consumer Tech",
    # MAR/DKNG added 2026-09-01, same Consumer & Retail discovery gap closed
    # below — but classified here, not there: MAR (Marriott) is a hotel/
    # travel-hospitality service alongside BKNG, not a store chain; DKNG
    # (DraftKings) is an internet-native betting platform alongside RBLX, not
    # a physical retailer — confirmed with the user.
    "MAR": "Consumer Tech", "DKNG": "Consumer Tech",
    "LLY": "Healthcare", "NVO": "Healthcare", "ABBV": "Healthcare",
    "ISRG": "Healthcare", "MRNA": "Healthcare", "REGN": "Healthcare",
    "UNH": "Healthcare", "JNJ": "Healthcare", "PFE": "Healthcare",
    "MRK": "Healthcare", "TMO": "Healthcare", "ABT": "Healthcare",
    "AMGN": "Healthcare", "BMY": "Healthcare", "MDT": "Healthcare", "DHR": "Healthcare",
    "BIIB": "Healthcare", "BSX": "Healthcare",
    # CVS/GILD/HCA/HIMS/SYK/VRTX added 2026-09-23 (Phase 3 C3): all 6 sit in
    # discovery_universe with no entry here, same raw-GICS-shadow class as the
    # fixes above -- a Movers-sourced pick in any of them fell back to the raw
    # provider GICS string, unknown to _SECTOR_IMPACT/RATE_SENSITIVITY. HIMS
    # (Healthcare, not Consumer Tech despite its consumer-facing telehealth
    # app) was the one genuinely ambiguous call here, confirmed with the owner.
    "CVS": "Healthcare", "GILD": "Healthcare", "HCA": "Healthcare",
    "HIMS": "Healthcare", "SYK": "Healthcare", "VRTX": "Healthcare",
    "JPM": "Financials", "V": "Financials", "MA": "Financials",
    "GS": "Financials", "XYZ": "Financials", "COIN": "Financials",
    "BX": "Financials", "BAC": "Financials", "WFC": "Financials",
    "C": "Financials", "MS": "Financials", "SCHW": "Financials", "BLK": "Financials",
    "COF": "Financials", "HOOD": "Financials",
    # AXP/SPGI/CME/ICE/PNC/USB/KKR/APO added 2026-09-01: all 8 are in the
    # discovery_universe "Financials" bucket (the Movers scan net, now
    # DB-backed via App Settings/reference_data.resolve_universe as of Commit
    # 3) alongside JPM/BAC/WFC/etc. above, but had no entry here, so a
    # Movers-sourced pick in any of them fell back to the raw provider GICS
    # string (commonly "Financial Services") — unknown to
    # _SECTOR_IMPACT/RATE_SENSITIVITY, so a Financials-blocking macro event
    # (NFP/CPI/Fed) could never suppress it via the Movers path even though a
    # curated name like JPM correctly would be. Same class as the BA (F-240),
    # F/GM (F-242) and Semiconductors (2026-09-01, 6a7ef61) gaps above.
    "AXP": "Financials", "SPGI": "Financials", "CME": "Financials",
    "ICE": "Financials", "PNC": "Financials", "USB": "Financials",
    "KKR": "Financials", "APO": "Financials",
    # BA was omitted here until 2026-08-16, so it fell back to the SECTOR_UNIVERSE
    # bucket label "Defense & Aerospace" — a label _SECTOR_IMPACT doesn't know —
    # and was silently exempt from the macro gate while LMT/RTX/NOC/GD were not.
    "LMT": "Defense", "RTX": "Defense", "NOC": "Defense", "GD": "Defense",
    "BA": "Defense",
    "XOM": "Energy", "CVX": "Energy", "OXY": "Energy", "COP": "Energy",
    "EOG": "Energy",
    # KMI/MPC/PSX/SLB/VLO/WMB added 2026-09-23 (Phase 3 C3): all 6 sit in
    # discovery_universe with no entry here, same raw-GICS-shadow class as
    # XOM/CVX/OXY/COP/EOG above -- a Movers-sourced pick in any of them fell
    # back to the raw provider GICS string, unknown to _SECTOR_IMPACT/
    # RATE_SENSITIVITY, so an Energy-blocking macro event could never
    # suppress it via the Movers path even though a curated peer would.
    "KMI": "Energy", "MPC": "Energy", "PSX": "Energy", "SLB": "Energy",
    "VLO": "Energy", "WMB": "Energy",
    "SPCX": "Communications",   # Specialty Telecom (Nasdaq classification)
    "T": "Communications", "VZ": "Communications", "TMUS": "Communications",
    # CMCSA added 2026-09-01: in discovery_universe's "Internet & Media"
    # bucket with no entry here, same raw-GICS-shadow class as the fixes
    # above. Classified with T/VZ/TMUS (dividend-paying, rate-sensitive
    # cable/broadband infrastructure economics) rather than Consumer Tech
    # despite the DIS/NFLX media precedent there — confirmed with the user,
    # distinct from WBD above.
    "CMCSA": "Communications",
    "CAT": "Industrials", "GE": "Industrials", "GEV": "Industrials",
    # Staples/retail. Explicit entries matter because the held path resolves from
    # the provider's GICS string ("Consumer Defensive"/"Consumer Cyclical"), which
    # would never match the pick path's bucket label.
    "COST": "Consumer Staples & Retail", "WMT": "Consumer Staples & Retail",
    "TGT": "Consumer Staples & Retail", "TJX": "Consumer Staples & Retail",
    "NKE": "Consumer Staples & Retail", "HD": "Consumer Staples & Retail",
    # Fintech/EV names that previously fell through to their bucket labels.
    "PYPL": "Financials", "RIVN": "EV & Auto",
    # LOW/SBUX/MCD/CMG/LULU/ROST/DG/DLTR/ULTA/KR/ORLY added 2026-09-01: all 11
    # are in the discovery_universe "Consumer & Retail" bucket (Movers scan
    # net) with no entry here, same raw-GICS-shadow class as the Financials/
    # Semiconductors/Software & Cloud/Internet & Media fixes above.
    # SBUX/MCD/CMG (restaurant chains) grouped here rather than Consumer Tech
    # since they're physical consumer retail, not tech/platform businesses —
    # no better existing fit despite not being grocery/apparel "staples."
    "LOW": "Consumer Staples & Retail", "SBUX": "Consumer Staples & Retail",
    "MCD": "Consumer Staples & Retail", "CMG": "Consumer Staples & Retail",
    "LULU": "Consumer Staples & Retail", "ROST": "Consumer Staples & Retail",
    "DG": "Consumer Staples & Retail", "DLTR": "Consumer Staples & Retail",
    "ULTA": "Consumer Staples & Retail", "KR": "Consumer Staples & Retail",
    "ORLY": "Consumer Staples & Retail",
    # LIN/DOW/APD/FCX/NUE, DUK/SO/D/AEP/EXC, AMT/PLD/EQIX/O/SPG added
    # 2026-09-02: Materials/Utilities/Real Estate had NO taxonomy coverage
    # anywhere in the app until this session — a ticker in any of them fell
    # back to the raw provider GICS string (e.g. "Basic Materials", "Utilities",
    # "Real Estate"), unknown to _SECTOR_IMPACT/RATE_SENSITIVITY/SECTOR_ETF/
    # _SECTOR_PROFILES, same class as the MRVL/BA/F/GM gaps above. User-
    # confirmed sector, ETF and correlation values (see macro_calendar.py
    # _SECTOR_IMPACT and this file's SECTOR_ETF/_SECTOR_PROFILES).
    "LIN": "Materials", "DOW": "Materials", "APD": "Materials", "FCX": "Materials", "NUE": "Materials",
    # ALB/NEM/CCJ added 2026-09-23 (Phase 3 C3): mining/extraction names
    # matching FCX above, same discovery_universe gap as LIN/DOW/APD/FCX/NUE.
    # CCJ (uranium mining) classified Materials rather than Energy -- it
    # extracts a mined commodity, it does not produce or refine fuel -- the
    # one genuinely ambiguous call here, confirmed with the owner.
    "ALB": "Materials", "NEM": "Materials", "CCJ": "Materials",
    "DUK": "Utilities", "SO": "Utilities", "D": "Utilities", "AEP": "Utilities", "EXC": "Utilities",
    # CEG/VST added 2026-09-23 (Phase 3 C3): matches EXC/DUK above, same
    # discovery_universe gap.
    "CEG": "Utilities", "VST": "Utilities",
    "AMT": "Real Estate", "PLD": "Real Estate", "EQIX": "Real Estate", "O": "Real Estate", "SPG": "Real Estate",
    # CSGP added 2026-12-13 (register row CsgpUncurated): held, but flagged by
    # the Sat 2026-12-12 weekly data-quality email as missing here, so its
    # sector came from the provider fallback. Owner 2026-12-13: Real Estate
    # (CoStar runs property data and marketplaces; it is not a REIT).
    "CSGP": "Real Estate",
    # CPA added 2026-12-17: held, flagged by 🩺 System Trust ⑦ "Held tickers
    # with no curated sector". Owner 2026-12-17: Copa Holdings (a Panama-based
    # airline, NYSE-listed), Industrials, the same bucket as FDX / UNP / UPS.
    "CPA": "Industrials",
    # SNDK added 2026-12-18: held, flagged by 🩺 System Trust ⑦ "Held tickers
    # with no curated sector". Owner 2026-12-18: SanDisk (NAND flash memory),
    # Semiconductors, the same bucket as MU. Yahoo's broad "Technology" label
    # is deliberately not translated (sector_vocab), so unmapped it sat outside
    # the Semiconductors weight the sector ceiling reads.
    "SNDK": "Semiconductors",
    # DE/EMR/ETN/FDX/HON/ITW/MMM/PH/PWR/UNP/UPS added 2026-09-23 (Phase 3 C3):
    # all 11 sit in discovery_universe with no entry here, same raw-GICS-
    # shadow class as the fixes above -- classified alongside CAT/GE/GEV.
    "DE": "Industrials", "EMR": "Industrials", "ETN": "Industrials",
    "FDX": "Industrials", "HON": "Industrials", "ITW": "Industrials",
    "MMM": "Industrials", "PH": "Industrials", "PWR": "Industrials",
    "UNP": "Industrials", "UPS": "Industrials",
    # 7 added 2026-10-01: found by scripts/predictive_analytics_audit.py's §5
    # unresolved-ticker list (sector_fit.py's 2026-09-30 gate fix made this
    # visible) -- each had surfaced as a watchlist/scanner pick with no entry
    # here, so it fell back to the raw provider/scanner label and was
    # invisible to the sector-ceiling and macro-suppression gates, same class
    # as every prior gap in this dict. DECK/ONON classified alongside NKE
    # (footwear/apparel, not a store chain) -- confirmed with the owner.
    "DECK": "Consumer Staples & Retail", "ONON": "Consumer Staples & Retail",
    # PM (Philip Morris International): classic consumer staple.
    "PM": "Consumer Staples & Retail",
    # RosterRefreshDue Tier A (owner 2026-12-20): scan-roster coverage gaps, mapped
    # before the App Settings roster save (reference_data requires an entry).
    # TSM: the largest foundry, a direct Semiconductors peer of AVGO / NVDA.
    "TSM": "Semiconductors",
    # KO, PG, PEP, MO, MDLZ, CL: consumer staples (beverages, household goods,
    # tobacco, snacks), same class as PM / COST / WMT.
    "KO": "Consumer Staples & Retail", "PG": "Consumer Staples & Retail",
    "PEP": "Consumer Staples & Retail", "MO": "Consumer Staples & Retail",
    "MDLZ": "Consumer Staples & Retail", "CL": "Consumer Staples & Retail",
    # ANET: networking hardware, classed with CSCO / HPE / DELL (owner 2026-12-20).
    "ANET": "Enterprise Tech",
    # SK Hynix (Korea Exchange) -- direct memory-chip peer of MU.
    "000660.KS": "Semiconductors",
    # Paysafe: a payments processor, same class as PYPL/XYZ/COIN.
    "PAY": "Financials",
    # ENVA (Enova, consumer lender, COF/AXP precedent) and WAL (Western
    # Alliance, a bank) added 2026-11-04 (MacroGap, owner U3): with no entry
    # they fell back to the provider's "Financial Services", which the macro
    # block set doesn't hold, so 📋 Watchlist called ENVA "Ready to Enter"
    # three days before Non-Farm Payrolls while Grow Today held back CME.
    "ENVA": "Financials", "WAL": "Financials",
    # FIVN (Five9, contact-center SaaS) and NTCT (NetScout, network
    # performance monitoring with a DDoS/security line) both classified
    # Enterprise Tech -- mature enterprise infrastructure, not a growth/AI-
    # narrative stock for FIVN, and "what it primarily IS" over its security
    # product line for NTCT -- confirmed with the owner (both genuinely
    # ambiguous calls).
    "FIVN": "Enterprise Tech", "NTCT": "Enterprise Tech",
}


def resolve_sector(ticker: str, fallback: str = "", *, owner_map=owner_sectors.CURRENT) -> str:
    """Single source of truth for a ticker's sector bucket: curated
    TICKER_SECTORS first, then the sector the OWNER set in the app for this
    name (`owner_sectors`, SectorSetInApp; `owner_map` defaults to the map in
    force for this run, `None` / `{}` = no owner rows, today's chain exactly;
    a row can never move a curated name, and a label that is not a curated
    sector is ignored), then a provider-supplied fallback (yfinance/scanner
    sector) TRANSLATED to a curated label where sector_vocab has an
    unambiguous one ("Financial Services" -> "Financials"), else the stripped
    raw provider label, then the UNCLASSIFIED_SECTOR catch-all. Used by both
    held-position classification and the Brief's pick path so a mapped name
    classifies the same way everywhere (macro-sector-gate plan, C3: a held and
    a candidate name with the same provider label land in the same bucket as
    the curated names the macro block set and the G-16 ceiling are keyed on).
    An untranslatable label (e.g. "Technology") stays raw."""
    # None-safe fallback: check truthiness BEFORE str() so a None/blank provider
    # sector falls through to UNCLASSIFIED_SECTOR — NOT the literal "None" (which
    # would dodge the breach-gate's "Other" exclusion). Mirrors the original
    # build_portfolio_df expression `(r.get("sector") or "").strip()`.
    _fb = str(fallback).strip() if fallback else ""
    return (
        TICKER_SECTORS.get(str(ticker).strip().upper())
        or owner_sectors.lookup(
            ticker, owner_sectors.current_map() if owner_map is owner_sectors.CURRENT else owner_map)
        or (_to_curated_sector(_fb) if _fb else None)
        # R7 C3 (MacroGap leg 2): a provider label that isn't a sector ("nan", "Unknown",
        # "None", "Watchlist", "Other") is the unclassified bucket, not a one-name sector
        # of its own: two such held names must not form a fake sector that trips the cap.
        or (None if _is_not_a_sector(_fb) else _fb)
        or UNCLASSIFIED_SECTOR
    )


# Signal text shown in place of the composite icon+label when fundamentals
# aren't available for a holding (any provider, e.g. funds/ETFs, or a stock
# mid-data-outage) -- mirrors quick_research.py's "Verdict withheld" text so
# the two surfaces agree instead of one showing a fabricated neutral-50
# composite. Deliberately NOT in constants.py: this is display text, not a
# decision threshold. Contains none of "Buy"/"Sell"/"Avoid"/"Hold" so every
# Signal-substring-gated card elsewhere (alerts(), rebalance_actions(),
# daily_briefing, rebalancer) stays dormant for a withheld row without needing
# its own bespoke check -- see the "Score Available" flag for the sites that
# DO need an explicit check (score comparisons, which a bare Signal check
# can't protect).
WITHHELD_SIGNAL = "❔ Verdict Withheld"


def protective_stop(
    current_price: float, avg_cost: float, atr_stop: float
) -> tuple[float, str]:
    """
    Ratchet stop upward as gains accumulate so profits are never fully surrendered.
    Returns (stop_price, label).
    """
    if avg_cost <= 0:
        return atr_stop, "ATR Stop"
    gain_pct = (current_price - avg_cost) / avg_cost * 100
    for threshold, multiplier, label in STOP_RATCHET_LEVELS:
        if gain_pct >= threshold:
            floor = avg_cost * (1 + multiplier)
            return round(max(atr_stop, floor), 2), label
    return round(atr_stop, 2), "ATR Stop"


def manual_stop_wins(manual_price: float, protective_stop_price: float) -> bool:
    """Single source for the manual-override policy: does a user's manual stop
    beat the auto (protective) stop?

    A manual stop wins ONLY when it is at least as TIGHT (>=) as the ratcheted
    protective stop — a manual sitting BELOW a fresh ratchet floor would erode
    profit protection, so the ratchet keeps winning there. Both surfaces that
    apply a manual override (build_portfolio_df, feeding the Brief; and the
    Analysis manual-stop merge) MUST gate through this one predicate — if the
    comparison ever drifts (e.g. >= tightened to >) on only one of them, a
    manual in the [ATR stop, ratchet floor) gap is accepted on one surface and
    rejected on the other, re-opening the split-brain closed 2026-07-07.
    """
    return bool(
        manual_price and manual_price > 0
        and protective_stop_price and manual_price >= protective_stop_price
    )


def stop_ladder(
    price: float,
    avg_cost: float,
    atr_val: float,
    atr_multiplier: float = ATR_STOP_MULT,
    tighten_multiplier: float | None = None,
    manual_stop: float | None = None,
    atr_stop_override: float | None = None,
) -> dict | None:
    """Full stop-management breakdown for ONE position at a given price — the
    single source behind the "How your stop is set" explainer + its what-if
    simulator on the Analysis page.

    FAITHFUL to the live engine by construction: it reuses `protective_stop`
    (the profit ratchet) and the same `price − mult × ATR` formula as
    `risk.atr_stop_loss`, so the explanation/simulation can never drift from the
    numbers the Brief and Scorecard actually act on. The simulator just calls
    this again with a hypothetical price.

    Args:
        price:              current (or hypothetical) price.
        avg_cost:           position average cost.
        atr_val:            current ATR(14) in dollars. Held constant across a
                            what-if (labelled "at today's volatility" in the UI)
                            — ATR is a short-horizon dollar range, not a function
                            of the price level.
        atr_multiplier:     initial-stop ATR multiple (ATR_STOP_MULT = the value
                            risk.atr_stop_loss uses).
        tighten_multiplier: if given (STOP_TIGHTEN_ATR_MULT), also return the
                            profit-lock "tighter alternative" level. None = omit.
        manual_stop:        an active user override; it wins ONLY when it is at
                            least as tight as the auto stop, exactly mirroring
                            build_portfolio_df's override guard.
        atr_stop_override:  when the caller already holds the engine's exact ATR
                            stop (bundle `r["stop"]`, computed from the UNrounded
                            ATR), pass it so the ladder's ATR stop is bit-exact
                            with the "Stop Loss" metric / Brief instead of being
                            re-derived from the rounded `atr_val` (avoids a ±$0.01
                            drift). None → derive from price − mult × atr_val.

    Returns None when the inputs can't form a stop (missing price/atr, or
    avg_cost ≤ 0 so there is no gain basis).
    """
    if not price or price <= 0 or not atr_val or atr_val <= 0 or avg_cost <= 0:
        return None

    gain_pct = (price - avg_cost) / avg_cost * 100.0
    atr_stop = round(atr_stop_override, 2) if atr_stop_override else round(price - atr_multiplier * atr_val, 2)

    # Ratchet floor for the CURRENT gain tier (display-only — which number
    # actually wins is decided by protective_stop below). Mirrors STOP_RATCHET_LEVELS
    # exactly; None until the gain reaches the first rung (+10%).
    ratchet_floor = None
    ratchet_floor_label = None
    for threshold, mult, label in STOP_RATCHET_LEVELS:
        if gain_pct >= threshold:
            ratchet_floor = round(avg_cost * (1 + mult), 2)
            ratchet_floor_label = label
            break

    # Authoritative auto stop + tier label (= max(ATR floor, ratchet floor)).
    auto_stop, tier_label = protective_stop(price, avg_cost, atr_stop)
    # Which NUMBER is in force pre-manual: the ratchet floor only wins when it is
    # actually higher than the ATR stop (the AAPL nuance — the tier label can say
    # "Breakeven guard" while the ATR stop is the number that binds).
    auto_source = "ratchet" if (ratchet_floor is not None and ratchet_floor >= atr_stop) else "atr"

    active_stop = auto_stop
    active_source = auto_source
    manual_applied = False
    # Same override policy as build_portfolio_df / the Analysis merge — route
    # through the shared predicate so this DISPLAY mirror can't drift from the
    # decision the Brief acts on (auto_stop is positive here, so it's a no-op
    # today, but it keeps all three manual-override surfaces single-sourced).
    if manual_stop_wins(manual_stop, auto_stop):
        active_stop = round(manual_stop, 2)
        active_source = "manual"
        manual_applied = True

    gap_pct = round((price - active_stop) / price * 100.0, 1)

    tighten_stop = None
    if tighten_multiplier:
        tighten_stop = round(price - tighten_multiplier * atr_val, 2)

    # Next ratchet rung the price has NOT reached yet — the "keep climbing" story:
    # at +N% your stop auto-ratchets to $floor (locks +M%). None past the top rung.
    next_tier = None
    for threshold, mult, label in sorted(STOP_RATCHET_LEVELS, key=lambda x: x[0]):
        if threshold > gain_pct:
            next_tier = {
                "gain_pct":      threshold,
                "trigger_price": round(avg_cost * (1 + threshold / 100.0), 2),
                "floor":         round(avg_cost * (1 + mult), 2),
                "label":         label,
            }
            break

    # Full profit-lock staircase (all rungs, ascending) — powers the staircase
    # visual. Each rung carries the PRICE that activates the tier and the stop
    # FLOOR it locks. reached = gain already at/above it; is_current = the highest
    # reached rung (the tier in force). Same avg_cost×(1+…) math as protective_stop.
    _reached = [t for t, _, _ in STOP_RATCHET_LEVELS if gain_pct >= t]
    _current_threshold = max(_reached) if _reached else None
    ratchet_rungs = [
        {
            "gain_pct":      threshold,
            "trigger_price": round(avg_cost * (1 + threshold / 100.0), 2),
            "floor":         round(avg_cost * (1 + mult), 2),
            "floor_pct":     round(mult * 100, 1),
            "label":         label,
            "reached":       gain_pct >= threshold,
            "is_current":    threshold == _current_threshold,
        }
        for threshold, mult, label in sorted(STOP_RATCHET_LEVELS, key=lambda x: x[0])
    ]

    return {
        "price":               round(price, 2),
        "avg_cost":            round(avg_cost, 2),
        "gain_pct":            round(gain_pct, 1),
        "atr_val":             round(atr_val, 2),
        "atr_multiplier":      atr_multiplier,
        "atr_stop":            atr_stop,
        "ratchet_floor":       ratchet_floor,
        "ratchet_floor_label": ratchet_floor_label,
        "tier_label":          tier_label,          # profit tier reached (protective_stop label)
        "tier_reached":        ratchet_floor is not None,
        "auto_stop":           auto_stop,
        "auto_source":         auto_source,          # "ratchet" | "atr" (which number wins pre-manual)
        "active_stop":         active_stop,
        "active_source":       active_source,        # "manual" | "ratchet" | "atr"
        "manual_applied":      manual_applied,
        "gap_pct":             gap_pct,
        "tighten_stop":        tighten_stop,
        "next_tier":           next_tier,
        "ratchet_rungs":       ratchet_rungs,
        "stopped_out":         price <= active_stop,
    }


def build_portfolio_df(
    holdings: list[dict], loaded_data: dict,
    manual_stops: dict | None = None,
    *, held_stops: dict | None,
) -> pd.DataFrame:
    """
    holdings: [{"ticker": "AVGO", "shares": 10, "avg_cost": 200.0}, ...]
    loaded_data: dict of ticker -> load_all() result
    held_stops: REQUIRED keyword (no default, finding #26 C3):
        {TICKER: result of held_stop_wiring.build_held_stops}. The automatic stop
        of every holding comes from here. `None`, or a ticker missing from it,
        reads "Stop Unavailable" -- never the old `risk.atr_stop_loss` /
        `protective_stop` engine, which `loaded_data[t]["stop"]` still feeds for
        fresh-entry sizing only (that value is never mutated here).
    manual_stops: optional {ticker: {"stop_price", "set_at", ...}} — when set
        for a ticker, the user's stop overrides the ATR-derived stop. All
        downstream consumers (Brief, Analysis, Scorecard, risk advisor) read
        the merged value via the returned "Stop" column. The "Stop Source"
        column records "manual" vs "ATR" / ratchet label so the UI can
        render a badge distinguishing user overrides from computed defaults.
    """
    manual_stops = manual_stops or {}
    rows = []
    dropped: list[dict] = []
    withheld: list[dict] = []
    for h in holdings:
        ticker = str(h.get("Ticker", h.get("ticker", "")) or "").strip().upper()
        shares = _safe_float(h.get("Shares", h.get("shares")))
        avg_cost = _safe_float(h.get("Avg Cost ($)", h.get("avg_cost")))
        if not ticker or shares <= 0 or avg_cost <= 0:
            if ticker:
                dropped.append({
                    "ticker": ticker, "shares": shares, "avg_cost": avg_cost,
                    "reason": "invalid_shares_or_cost",
                })
            continue
        r = loaded_data.get(ticker)
        if not r or not r.get("current_price"):
            # D4: this ticker's entry is fine (valid shares/cost, just checked
            # above) -- every provider simply failed to price it. Previously
            # `continue`d WITHOUT recording it here, unlike the case just
            # above, so it reached neither the dropped_holdings banner NOR
            # the weight-denominator's awareness: total_val below sums only
            # SURVIVING rows, so silently dropping a real position shrinks
            # the denominator and inflates every remaining holding's
            # Weight (%) with no disclosure anywhere (CLAUDE.md's "never
            # silently filter" rule). "reason" lets the banner tell this
            # apart from a genuine data-entry problem -- telling the user to
            # "check the entry" for a name whose entry is fine would send
            # them looking for a bug that isn't there. `ticker` is guaranteed
            # non-empty here (the `not ticker` branch above already
            # continued otherwise), unlike the invalid-shares-or-cost case
            # just above where that guard is load-bearing.
            dropped.append({
                "ticker": ticker, "shares": shares, "avg_cost": avg_cost,
                "reason": "no_price_data",
            })
            continue

        price = r["current_price"]
        market_val = round(price * shares, 2)
        cost_basis = round(avg_cost * shares, 2)
        pnl_dollar = round(market_val - cost_basis, 2)
        pnl_pct = round((price - avg_cost) / avg_cost * 100, 1)

        # Stop data integrity: missing stop is a data issue, not a position issue.
        # Never silently substitute a fabricated stop — that would let mechanical
        # SELL rules fire on a number nobody chose. Surface None downstream so
        # consumers can treat it as "manual review required."
        # The automatic stop is the HELD stop (held_stop_wiring), built from
        # completed sessions only. Missing / None -> "Stop Unavailable".
        _hs = held_stops.get(ticker) if isinstance(held_stops, dict) else None
        _hs = _hs if isinstance(_hs, dict) else {}
        _hc = _hs.get("components")
        _hc = _hc if isinstance(_hc, dict) else {}
        try:
            _auto = float(_hs.get("stop")) if _hs.get("stop") is not None else None
        except (TypeError, ValueError):
            _auto = None
        if _auto is not None and not (_auto == _auto and _auto > 0):
            _auto = None
        stop_label = (str(_hs.get("label") or "Stop Unavailable")
                      if _auto is not None else "Stop Unavailable")
        # Saved full-history floor (#26 C3c): "Stop Saved" / "Stop Saved On" are set
        # ONLY when the floor bound (state "applied"), so the explainer shows its
        # "saved" row only then. `_auto` is already the floored value; a manual stop
        # is composed after it below, exactly as before.
        _fl = _hs.get("floor")
        _fl = _fl if isinstance(_fl, dict) else {}
        _saved_stop, _saved_on, _saved_label = None, None, None
        if _auto is not None and _fl.get("state") == "applied":
            _saved_label = _fl.get("label")
            try:
                _saved_stop = float(_fl.get("value"))
            except (TypeError, ValueError):
                _saved_stop = None
            _so = _fl.get("set_on")
            _saved_on = _so.isoformat() if hasattr(_so, "isoformat") else (None if _so is None else str(_so))
        # Carried stop (SlidingStop C3): "Stop Carried" / "Stop Carried On" are set ONLY
        # when the carry bound (state "applied"), the same pattern as "Stop Saved".
        # `_auto` is already the carried value; a manual stop is composed after it.
        _cy = _hs.get("carry")
        _cy = _cy if isinstance(_cy, dict) else {}
        _carried_stop, _carried_on = None, None
        if _auto is not None and _cy.get("state") == "applied":
            try:
                _carried_stop = float(_cy.get("value"))
            except (TypeError, ValueError):
                _carried_stop = None
            _co = _cy.get("set_on")
            _carried_on = _co.isoformat() if hasattr(_co, "isoformat") else (None if _co is None else str(_co))

        # Manual-stop override: user actioned a Brief "raise stop" recommendation
        # and recorded the new level. Persisted in Supabase manual_stops table
        # and merged here so every downstream consumer sees the user's stop,
        # not the ATR-derived default. Two semantic guards:
        #   1. Only override if the manual stop is TIGHTER (closer to price) —
        #      a stale manual stop below a fresh ratchet floor would erode
        #      profit protection; the ratchet should win in that case.
        #   2. Stop Type column flips to "Manual" so the UI badges it; the
        #      original ATR/Ratchet label is preserved in Stop Type Auto so
        #      Trade Plan can show "your manual stop overrides ATR Stop $X".
        _ms = manual_stops.get(ticker) if manual_stops else None
        stop_type_auto = stop_label if _auto is not None else None
        # compose_with_manual (imported here: held_stop imports this module) is
        # manual_stop_wins plus the rule that a valid manual stop still applies
        # when the automatic stop is unavailable.
        from stock_analyzer.held_stop import compose_with_manual as _compose
        from stock_analyzer.held_stop_wiring import full_note as _full_stop_note
        _ms_price = None
        if _ms:
            try:
                _ms_price = float(_ms.get("stop_price") or 0)
            except (TypeError, ValueError):
                _ms_price = None
        stop, _is_manual = _compose(_auto, _ms_price)
        if _is_manual:
            stop_label = "Manual"
        gap_to_stop = (round((price - stop) / price * 100, GAP_TO_STOP_ROUND_DECIMALS)
                       if stop is not None else None)

        # Verdict-basis resolution (pillar_availability.verdict_basis — the ONE
        # shared function, so the duplicated availability expressions cannot
        # drift). bundle_loader/fundamentals.py/valuation.py return a
        # FABRICATED neutral 50 (baked into r["total"]) plus availability flags
        # when core metrics are absent from every provider (an ETF/fund with no
        # fundamentals, a stock mid-data-outage) and, since 2026-10-15, when
        # the technical pillar had too little price history (t_available).
        # "equity" = bq, val and technical all measured; "etf" = an ETF with a
        # real etf_total and a measured technical pillar (asset_type-gated, so
        # a stock can NEVER take this branch); "withheld" = neither -> no
        # composite Score/Signal, which also stops a false weak-conviction trim
        # card downstream. Fail-open on a missing flag: a legacy bundle reads
        # as available. Price-based protection (stops, concentration, ladder)
        # never reads this and is unaffected.
        _basis = verdict_basis(r)
        if _basis == "withheld":
            # Stop state (`young_holding_stop.stop_state`: the one rule, which reuses
            # `compose_with_manual`): the notice must not say a stop protects a name
            # that has none (a new listing under HELD_STOP_MIN_BARS bars). Additive keys.
            from stock_analyzer.young_holding_stop import stop_state as _stop_state
            _ss = _stop_state(_hs, _ms)
            withheld.append({
                "ticker": ticker,
                "missing": unmeasured_pillars(r),
                "t_bars": r.get("t_bars"),
                "stop_state": _ss["state"],
                "manual_stop": _ss["manual_price"],
                "stop_reason": _ss["reason"],
            })

        # Three-way Score/Signal resolution: "equity" is completely unchanged
        # from Phase 0 — byte-identical for every stock. "etf" surfaces the
        # ETF-specific composite/rec instead of a withhold. "withheld" -> the
        # existing Phase 0 withheld behavior, unchanged.
        if _basis == "equity":
            _signal = f"{r['rec']['icon']} {r['rec']['label']}"
            _score = r["total"]
            _score_available = True
        elif _basis == "etf":
            _signal = f"{r['etf_rec']['icon']} {r['etf_rec']['label']}"
            _score = r["etf_total"]
            _score_available = True
        else:
            _signal = WITHHELD_SIGNAL
            _score = None
            _score_available = False

        _ls = _hs.get("last_session") if _auto is not None else None
        _last_session = (_ls.isoformat() if hasattr(_ls, "isoformat")
                         else (None if _ls is None else str(_ls)))
        # FixedPctTrimRepeatsAfterLog C2: the session of the held stop's high-water close (the
        # profit-lock trim's anchor), ISO like "Stop Last Session"; None when there is none.
        _hws = _hs.get("hw_session")
        _hw_session = (_hws.isoformat() if hasattr(_hws, "isoformat")
                       else (None if _hws is None else str(_hws)))

        rows.append({
            "Ticker": ticker,
            # Sector: prefer the curated granular bucket (Semiconductors, AI &
            # Data, …); fall back to the ticker's actual yfinance .info sector
            # (already fetched by load_all) before the "Other" catch-all. Without
            # this, every unmapped name piled into "Other", inflating it past the
            # hard cap (ESTC, a Tech/Software name, landed in a 44% "Other"
            # bucket) — a classification artifact, not a real concentration.
            "Sector": resolve_sector(ticker, r.get("sector")),
            "Shares": int(shares),
            # Shares stays int as the Today's-P&L snapshot baseline; sizing / sell-all text reads Shares Exact.
            "Shares Exact": float(shares),
            "Avg Cost": avg_cost,
            "Price": price,
            "Market Value": market_val,
            "P&L ($)": pnl_dollar,
            "P&L (%)": pnl_pct,
            "Weight (%)": 0.0,
            "Stop": stop,
            "Stop Type": stop_label,
            "Stop Type Auto": stop_type_auto,
            # Held-stop detail (scalars only; None when there is no auto stop):
            # explainer, degraded-basis banner and the Home memo read these.
            "Auto Stop": _auto,
            "Stop Basis": _hs.get("basis") if _auto is not None else "unavailable",
            "Stop Since": _hs.get("since") if _auto is not None else None,
            # StopBreachNextOpenInSession: the last completed close the stop was built
            # from and its session (ISO date), so `stop_breach_timing` can tell a breach at
            # a completed close from a dip today. None when absent (legacy / snapshot rows).
            "Stop Last Close": _hs.get("last_close") if _auto is not None else None,
            "Stop Last Session": _last_session,
            "Stop Note": _full_stop_note(_hs) if _hs else "No stop could be built for this holding.",
            "Stop Saved": _saved_stop,
            "Stop Saved On": _saved_on,
            # R5 C3 (additive, for `held_stop_view.from_row`): the applied floor's own
            # component label, and the result's ratchet tier label (a carried stop
            # renames "Stop Type Auto" to "Carried Stop", which would drop it)
            "Stop Saved Label": _saved_label,
            "Stop Ratchet Label": _hs.get("ratchet_label") if _auto is not None else None,
            "Stop Carried": _carried_stop,
            "Stop Carried On": _carried_on,
            "Stop Entry": _hc.get("entry"),
            "Stop Trailing": _hc.get("trailing"),
            "Stop Ratchet": _hc.get("ratchet"),
            "Stop ATR": _hs.get("atr_last"),
            "Stop HW Close": _hs.get("hw_close"),
            "Stop HW Session": _hw_session,
            "Manual Stop Set At": (_ms or {}).get("set_at") if _ms else None,
            "Gap to Stop (%)": gap_to_stop,
            "Signal": _signal,
            "Score":  _score,
            "Score Available": _score_available,
        })

    df = pd.DataFrame(rows)
    if not df.empty:
        total_val = float(df["Market Value"].sum())
        if total_val > 0:
            df["Weight (%)"] = (df["Market Value"] / total_val * 100).round(1)
        else:
            # Every row has a 0 market value — cold cache or every yfinance call
            # failed. Leave Weight at its 0.0 default rather than letting
            # inf/NaN propagate into rebalancer / risk_advisor / brief gates.
            df["Weight (%)"] = 0.0
        # An all-withheld book (e.g. every holding is a fund/ETF) would leave
        # "Score" as an object-dtype column of all `None`, which raises on
        # round()/float() downstream (an all-ETF edge case) rather than
        # comparing cleanly like a normal missing-numeric value. Coercing to
        # float64 turns None -> NaN, which every numeric comparison/rounding
        # already handles safely throughout this codebase.
        df["Score"] = pd.to_numeric(df["Score"], errors="coerce")
    # Never silently filter (CLAUDE.md UI-suppression rule) — pandas .attrs is
    # pure metadata (no signature/call-site change for the 3 existing callers,
    # invisible to DataFrame equality/column checks), read by app.py to render
    # a visible banner for whichever holdings got dropped above.
    df.attrs["dropped_holdings"] = dropped
    df.attrs["score_withheld"] = withheld
    return df


def sector_exposure(portfolio_df: pd.DataFrame) -> pd.DataFrame:
    if portfolio_df.empty:
        return pd.DataFrame()
    return (
        portfolio_df.groupby("Sector")["Market Value"]
        .sum()
        .reset_index()
        .rename(columns={"Market Value": "Value"})
        .assign(Pct=lambda d: (d["Value"] / d["Value"].sum() * 100).round(1))
        .sort_values("Pct", ascending=False)
    )


def alerts(
    portfolio_df: pd.DataFrame,
    held_data: dict | None = None,
    deterioration: list[dict] | None = None,
    pt_cut_signals: dict[str, dict] | None = None,   # ticker -> analyst_targets.detect_pt_cut() output
    now_et=None,
) -> list[dict]:
    """
    Returns list of alert dicts with keys: level, msg, category. Per-holding
    alerts (stop, concentration, bearish-signal) also carry `ticker`, and a
    breached stop (rounded gap <= 0) carries `breached: True`; earnings,
    revisions, sector and signal-change alerts carry no `ticker` / `breached`.
    Levels: danger, warning, info.
    Categories: stop, signal, concentration, earnings, revisions.

    `deterioration` (optional): the same exit_advisor.assess_holding payload list
    daily_briefing.deterioration_signals() computes for the Daily Brief — passed in
    so bearish-signal alerts can be annotated with the ticker's current WATCH/TRIM/
    EXIT tier (if any), rather than computing a fourth, independent "should this be
    trimmed" read (2026-07-29 audit H4).

    `pt_cut_signals` (optional): ticker -> analyst_targets.detect_pt_cut() output,
    fires an independent "revisions" alert on a consensus price-target cut even
    without an accompanying rating action (F-169 Phase 2 — closes the gap the
    rating-change watch flag below cannot see).

    `now_et` (optional aware datetime; None -> `market_time.now_et()`): the clock the
    stop-breach wording is decided at (`stop_breach_timing`); a breached alert carries the
    decision as `timing`.
    """
    from datetime import datetime as _datetime

    _det_tier = {d["ticker"]: d["tier"] for d in (deterioration or []) if d.get("ticker")}

    result = []
    if portfolio_df.empty:
        return result
    _now = now_et if now_et is not None else _market_time.now_et()

    for _, row in portfolio_df.iterrows():
        w      = row["Weight (%)"]
        gap    = row["Gap to Stop (%)"]
        pnl    = row["P&L (%)"]
        signal = row["Signal"]
        ticker = row["Ticker"]

        # Stop proximity — skip when stop data is unavailable (gap is None),
        # otherwise the comparison crashes. Stop-unavailable is surfaced
        # separately via the Stop Type column.
        if gap is None or pd.isna(gap):
            result.append({
                "level": "warning", "category": "stop", "ticker": ticker,
                "msg": f"🟡 **{ticker}** — stop data unavailable; set a manual stop in your broker",
            })
        elif gap <= 0 or stop_breach_timing.margin_close_breach(gap, row, _now):
            # Breached (the rounded gap the Brief's breach rule uses): finding #24.
            # BreachBuildMarginSplit: also a close breach with the price within the recovery
            # margin above the stop, the card Act Today builds for it.
            from stock_analyzer.stop_breach_text import alert_breach_msg
            _t = stop_breach_timing.decide_for_row(row, _now)
            result.append({
                "level": "danger", "category": "stop", "ticker": ticker,
                "breached": True, "timing": _t, "gap": gap, "stop": row["Stop"],
                "msg": alert_breach_msg(ticker, gap, row["Stop"], timing=_t),
            })
        elif _stop_proximity.in_at_risk_band(gap):
            # R7 C1: inclusive at POSITION_AT_RISK_GAP_PCT, the same band the Brief and the
            # position lifecycle use (it was strict `<` here: a gap of exactly the constant read
            # "monitor closely" on this page and at risk everywhere else).
            result.append({
                "level": "danger", "category": "stop", "ticker": ticker,
                "msg": f"🔴 **{ticker}** is within {gap:.1f}% of stop ${row['Stop']:.2f}. A close below it is a full exit at the next open.",
            })
        elif gap < APPROACHING_STOP_GAP_PCT:
            result.append({
                "level": "warning", "category": "stop", "ticker": ticker,
                "msg": f"🟡 **{ticker}** is {gap:.1f}% above stop ${row['Stop']:.2f} — monitor closely",
            })

        # Concentration
        if w > SINGLE_NAME_CEILING:
            result.append({
                "level": "warning", "category": "concentration", "ticker": ticker,
                "msg": f"⚠️ **{ticker}** is {w:.1f}% of portfolio — above {SINGLE_NAME_CEILING}% concentration threshold",
            })

        # Bearish signal on profitable or losing position
        _tier_note = f" (deterioration tier: {_det_tier[ticker]})" if ticker in _det_tier else ""
        if "Sell" in signal and pnl > ALERT_PNL_PROFIT_TAKE_PCT:
            result.append({
                "level": "warning", "category": "signal", "ticker": ticker,
                "msg": f"📉 **{ticker}** signal turned bearish with {pnl:.1f}% gain — consider taking partial profits{_tier_note}",
            })
        if "Sell" in signal and pnl < ALERT_PNL_STOP_LOSS_PCT:
            result.append({
                "level": "danger", "category": "signal", "ticker": ticker,
                "msg": f"⛔ **{ticker}** bearish signal with {pnl:.1f}% loss — stop at ${row['Stop']:.2f}{_tier_note}",
            })

    # Sector concentration (RiskAdvisorElevatedVsRoom): the app's decision per sector,
    # from the RAW market-value share (`concentration_band`); a sector under the cap has
    # no line, the unclassified bucket is outside the cap.
    _raw_al = _concentration_band.raw_sector_pcts(portfolio_df)
    if _raw_al:
        _al_top = max(_raw_al.values())
        for _sec, _pct in _raw_al.items():
            _bd = _concentration_band.sector_band(_pct)
            if _bd not in (_concentration_band.AT_CAP, _concentration_band.TRIM):
                continue
            _txt = _concentration_band.pct_text(_pct)
            if _pct < _al_top:
                _msg = (f"🏭 **{_sec}** is {_txt}% of portfolio, at or above your "
                        f"{SECTOR_CEILING:.0f}% sector cap: new buys in it are held. No trim: "
                        f"🏠 Act Today sizes a sector trim only for your largest sector.")
            elif _bd == _concentration_band.TRIM:
                _msg = (f"🏭 **{_sec}** is {_txt}% of portfolio, at or above the "
                        f"{SECTOR_TRIM_TRIGGER:.0f}% sector trim trigger: new buys in it are "
                        f"held, and 🏠 Act Today states today's trim of it back to "
                        f"{SECTOR_ELEVATED:.0f}% of what stays invested.")
            else:
                _msg = (f"🏭 **{_sec}** is {_txt}% of portfolio, at or above your "
                        f"{SECTOR_CEILING:.0f}% sector cap: new buys in it are held. No trim "
                        f"below {SECTOR_TRIM_TRIGGER:.0f}%.")
            result.append({"level": "warning", "category": "concentration", "msg": _msg})

    # ── Data-driven alerts (require held_data) ────────────────────────────────
    if held_data:
        today = _today_et()
        for _, row in portfolio_df.iterrows():
            ticker = row["Ticker"]
            r      = held_data.get(ticker, {})

            # Earnings proximity
            earn = r.get("earnings")
            if earn:
                # Same parse as the Brief / Signals / Playbook (first 10 chars), so a
                # timestamped date can't drop out of this alert only. A malformed
                # provider string returns None: isolated to this ticker.
                days = _trim_sizing.days_to_earnings(earn, today)
                if days is not None:
                    # #25: a name reporting TODAY reads by its report window (the clock is the
                    # one the stop-breach wording uses); None for any other day / state.
                    _rw_alert = _report_day.alert(
                        ticker, earn, _trim_sizing.day0_report_state(r, earn, days, _now))
                    if _rw_alert is not None:
                        result.append({
                            "level": _rw_alert[0], "category": "earnings", "msg": _rw_alert[1],
                        })
                    elif 0 <= days <= EARNINGS_CRITICAL_DAYS:
                        result.append({
                            "level": "danger", "category": "earnings",
                            "msg": (
                                f"📅 **{ticker}** earnings in **{days} day{'s' if days != 1 else ''}** ({earn}) "
                                f"— decide your position size before the report"
                            ),
                        })
                    elif EARNINGS_CRITICAL_DAYS < days <= EARNINGS_IMMINENT_DAYS:
                        result.append({
                            "level": "warning", "category": "earnings",
                            "msg": f"📅 **{ticker}** reports earnings in {days} days ({earn}) — review ahead of report",
                        })

            # Analyst rating-change flag (U8, finding #22): one shared watch-only
            # rule (revision_flag), never danger. `rating` is the same read the
            # Brief / Playbook / Signals checklist use, so every surface agrees
            # on which tickers are flagged; unknown / missing never fires.
            _rating = _revision_flag.read(r)
            _rating_fired = False
            if _revision_flag.is_flagged(_rating):
                result.append({
                    "level": "warning", "category": "revisions",
                    "msg": f"⚑ **{ticker}** — {_revision_flag.flag_line(_rating)}",
                })
                _rating_fired = True

            # Analyst price-target cut (F-169 Phase 2 — independent of rating
            # action; see docs/architecture.md §6.23). A WARNING-level cut is skipped
            # when the rating flag above already fired for this ticker — both are bearish
            # "revisions" reads on the same name, so surfacing the PT cut too
            # would stack two alerts in one category rather than add a
            # genuinely new one (Opus review, 2026-07-31).
            # Only a WARNING-level cut is skipped under the rating flag: a danger
            # cut is a separate, stronger detector and must not be hidden by the
            # watch-only flag.
            _pt_raw = pt_cut_signals.get(ticker) if isinstance(pt_cut_signals, dict) else None
            _pt_raw = _pt_raw if isinstance(_pt_raw, dict) else {}
            pt = _pt_raw if (not _rating_fired or _pt_raw.get("level") == "danger") else {}
            _no_rating = "" if _rating_fired else "no rating change, but "
            if pt.get("level") == "danger":
                result.append({
                    "level": "danger", "category": "revisions",
                    "msg": (
                        f"🎯 **{ticker}** consensus price target cut {pt['pct_change'] * 100:.1f}% "
                        f"over {PT_TARGET_LOOKBACK_DAYS} trading days "
                        f"(${pt['compare_target']:.2f} → ${pt['newest_target']:.2f}) — {_no_rating}"
                        f"analysts are marking down the outlook"
                    ),
                })
            elif pt.get("level") == "warning":
                result.append({
                    "level": "warning", "category": "revisions",
                    "msg": (
                        f"🎯 **{ticker}** consensus price target down {pt['pct_change'] * 100:.1f}% "
                        f"over {PT_TARGET_LOOKBACK_DAYS} trading days — monitor"
                    ),
                })

    return result


def rebalance_actions(
    portfolio_df: pd.DataFrame,
    deterioration: list[dict] | None = None,
    earnings_days: dict[str, int] | None = None,
    report_states: dict[str, dict] | None = None,
) -> list[dict]:
    """
    Returns structured recommendation dicts instead of plain strings.
    Each dict carries the trigger condition and all data needed for the
    evidence panel in app.py (which also injects score breakdowns from held_data).

    `deterioration` (optional): see `alerts()`'s docstring — same annotation-only
    pattern, applied to the "review" (bearish-signal) action type here.

    `earnings_days` (optional): upper-cased ticker -> days to earnings
    (`trim_sizing.earnings_days_by_ticker`). In earnings week a trim is sized by
    the shared earnings-week rule (target EARNINGS_OVERWEIGHT_TRIM_TO_PCT) instead
    of SINGLE_NAME_CEILING; the action carries `target_weight` / `basis` /
    `earnings_days`.

    `report_states` (#25, optional): upper-cased ticker -> `report_window.state` for the names
    reporting TODAY or, ReportDayAhead, a session or more ahead (`trim_sizing.report_states_by_
    ticker`). A name whose pre-report window has closed (OUT / CLOSED, including a day-ahead name
    with no session left) is already omitted from `earnings_days` (`earnings_days_by_ticker(
    now_et=)`), so it reads as outside earnings week; for one still in it, OPEN words the
    action's `earnings_note` "before today's close" and MAYBE words the trim as a condition.
    None = today's wording unchanged.
    """
    _det_tier = {d["ticker"]: d["tier"] for d in (deterioration or []) if d.get("ticker")}
    actions = []
    if portfolio_df.empty:
        return actions
    for _, row in portfolio_df.iterrows():
        w      = row["Weight (%)"]
        pnl    = row["P&L (%)"]
        ticker = row["Ticker"]
        price  = row["Price"]
        shares = _trim_sizing.exact_shares(row)
        signal = row["Signal"]
        score  = row["Score"]
        stop   = row["Stop"]
        gap    = row["Gap to Stop (%)"]
        mval   = row["Market Value"]
        avg_cost = row["Avg Cost"]

        # EW C2: inside earnings week the ONE shared decision
        # (trim_sizing.earnings_week_decision) sizes the trim regardless of P&L
        # (U1b). A4 C3a-ii: outside it, and for a None decision, the standing card now fires
        # on the SHARED rule (concentration_trim: strictly above SINGLE_NAME_TRIM_TRIGGER, no
        # gain condition; owner Q4 2026-12-22). The `rebal_trim` history capture still
        # re-filters on the gain (rec_events_capture._build_rebal_trim_rows), so no row
        # is written for a no-gain card. In the window a None decision implies
        # w <= SINGLE_NAME_TRIM_TRIGGER, so concentration_trim reads "in_window" there.
        _ed = (earnings_days or {}).get(str(ticker).upper())
        _dec = (
            _trim_sizing.earnings_week_decision(w, len(portfolio_df), shares)
            if _trim_sizing.in_earnings_window(_ed) else None
        )
        _floor_pct = None
        _earn_note = None
        if _dec is not None or concentration_trim.decide(w, shares, _ed).get("state") in ("trim", "subshare"):
            # Trim to the target: sell (w - target)% of the BOOK, i.e. the
            # fraction (w - target)/w of this position. (Pre-2026-10-23 this
            # divided by 100, understating the trim by w/100.) Floor the share
            # count; a sub-one-share excess sizes 0 shares (action still emitted,
            # but urgency "low" and sized=False: no sell call is actually made).
            if _dec is not None:
                _target, _basis = _dec["target_pct"], _dec["basis"]
                _floor_pct = _dec["floor_pct"]
                _when = "today" if _ed == 0 else f"in {_ed}d"
                if _basis == "earnings_week":
                    _title = "Oversized Going Into Earnings"
                    _trigger = (
                        f"Weight {w:.1f}% with earnings {_when}, above the {_floor_pct:.1f}% "
                        f"earnings-week line, so the earnings-week rule trims to {_target:.0f}%"
                    )
                    _earn_note = (
                        f"Earnings {_when} — sized by the same earnings-week rule the "
                        f"🏠 Brief and 🔔 Catalyst Watch use."
                    )
                else:
                    _title = "Over the Single-Name Ceiling Going Into Earnings"
                    _trigger = (
                        f"Weight {w:.1f}% with earnings {_when}: at or under the {_floor_pct:.1f}% "
                        f"earnings-week line but over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% "
                        f"single-name trigger, so the standing trim to "
                        f"{SINGLE_NAME_CEILING:.0f}% applies"
                    )
                    _earn_note = (
                        f"Earnings {_when}: at or under the {_floor_pct:.1f}% earnings-week line, "
                        f"so the standing {SINGLE_NAME_CEILING:.0f}% ceiling trim applies "
                        f"before the report (the same earnings-week rule the 🏠 Brief and "
                        f"🔔 Catalyst Watch use)."
                    )
            else:
                _target, _basis = SINGLE_NAME_CEILING, "ceiling"
                _title = "Over the Single-Name Trim Trigger"
                _trigger = (f"Weight {w:.1f}% is over the {SINGLE_NAME_TRIM_TRIGGER:.0f}% "
                            f"single-name trim trigger")
            trim_val    = mval * (w - _target) / w if w > 0 else 0.0
            trim_shares = _trim_sizing.shares_to_trim(shares, w, _target)
            _rw_rb = (report_states or {}).get(str(ticker).upper()) if _ed is not None else None
            if _rw_rb is not None:
                _earn_note = _report_day.rebalance_note(_rw_rb, _earn_note, trim_shares)
            actions.append({
                "type":    "trim",
                "urgency": "medium" if trim_shares >= 1 else "low",
                "sized":   trim_shares >= 1,
                "ticker":  ticker,
                "title":   _title,
                "trigger": _trigger,
                "target_weight": _target,
                "basis":   _basis,
                "floor_pct": _floor_pct,
                "earnings_note": _earn_note,
                "earnings_days": _ed,
                "n_positions": len(portfolio_df),
                **({"report_window": _rw_rb["state"]} if _rw_rb is not None else {}),
                "trim_shares": trim_shares,
                "trim_val":    trim_val,
                "weight":  w,
                "pnl":     pnl,
                "price":   price,
                "shares":  shares,
                "stop":    stop,
                "stop_type": row["Stop Type"],
                "gap":     gap,
                "score":   score,
                "signal":  signal,
                "mval":    mval,
                "avg_cost": avg_cost,
            })

        if "Strong Buy" in signal and w < REBALANCE_ADD_UNDERSIZED_PCT and score > REBALANCE_ADD_MIN_SCORE:
            actions.append({
                "type":    "add",
                "urgency": "low",
                "ticker":  ticker,
                "title":   "High-Conviction Position Undersized",
                "trigger": f"Strong Buy signal ({score:.0f}/100) but only {w:.1f}% of portfolio",
                "weight":  w,
                "pnl":     pnl,
                "price":   price,
                "shares":  shares,
                "stop":    stop,
                "stop_type": row["Stop Type"],
                "gap":     gap,
                "score":   score,
                "signal":  signal,
                "mval":    mval,
                "avg_cost": avg_cost,
            })

        if "Sell" in signal and pnl > 0:
            # Treat unknown gap as elevated urgency — without a stop in place,
            # a profitable Sell signal needs manual review now, not later.
            _gap_close = (gap is None) or (gap < REBALANCE_REVIEW_GAP_PCT)
            urgency = "high" if (score < COMPOSITE_SELL or _gap_close) else "medium"
            # Floored (owner 2026-10-23: no 0-share or rounded-up-to-1 trim); 0
            # for a 1-share or sub-1-share holding. The bare halving (`shares / 2`)
            # here is a known hardcoded literal (no constants.py value; register
            # row PortfolioSellHalfLiteral, L5), not a sized rule from the macro
            # playbook, which sizes no sale since Q8 2026-12-30.
            half_shares = math.floor(shares / 2) if shares == shares and shares > 0 else 0
            _tier = _det_tier.get(ticker)
            _trigger = f"Composite score {score:.0f}/100 ({signal.split()[-1]}) while position is +{pnl:.1f}% profitable"
            if _tier:
                _trigger += f" (deterioration tier: {_tier})"
            actions.append({
                "type":       "review",
                "urgency":    urgency,
                "ticker":     ticker,
                "title":      "Bearish Signal on Profitable Position",
                "trigger":    _trigger,
                "half_shares": half_shares,
                "weight":     w,
                "pnl":        pnl,
                "price":      price,
                "shares":     shares,
                "stop":       stop,
                "stop_type":  row["Stop Type"],
                "gap":        gap,
                "score":      score,
                "signal":     signal,
                "mval":       mval,
                "avg_cost":   avg_cost,
            })
    return actions


# ── Relative Strength vs Sector ───────────────────────────────────────────────

# Maps each sector to the most widely used sector ETF benchmark
SECTOR_ETF = {
    "Semiconductors":  "SOXX",
    "Consumer Tech":   "XLY",
    "Healthcare":      "XLV",
    "Energy":          "XLE",
    "Defense":         "ITA",
    "Financials":      "XLF",
    "Clean Energy":    "ICLN",
    "Cybersecurity":   "CIBR",
    "AI & Cloud":      "IGV",
    "AI & Data":       "IGV",
    "EV & Auto":       "DRIV",
    "Enterprise Tech": "IGV",
    # Added 2026-08-21 (F-240 follow-up, user-confirmed) — these two SECTOR_UNIVERSE
    # buckets (added 2026-08-16) had no ETF benchmark, so their names could never
    # register in daily_briefing's top-3 "leading sectors" (built by fetching
    # returns only for SECTOR_ETF.values()), which meant they could never receive
    # _sector_bonus's +5 ranking bonus even when genuinely leading — a silent
    # under-ranking, never a wrong pick (the bonus only ever adds, never gates).
    # Also sharpens the SPY-fallback sector-relative-alpha reads in perf_advisor.py
    # and the Relative Strength / Sector Rotation tabs for the same two sectors.
    "Industrials":     "XLI",
    "Communications":  "XLC",
    # Added 2026-08-25 (user-confirmed) — "Consumer Staples & Retail" (COST/NKE/
    # TJX/WMT/TGT/HD) had no ETF benchmark at all, the same under-ranking gap
    # Industrials/Communications had above, plus it could never be diagnosed
    # via a substring match against any existing key (no collision, just a
    # flat-out missing mapping). XLY ("Consumer Tech") and XLP would each
    # recreate a same-ETF collision with an existing bucket, so XRT (SPDR S&P
    # Retail ETF) was chosen as a distinct proxy that doesn't overlap either.
    "Consumer Staples & Retail": "XRT",
    # Added 2026-09-02 (F-240 follow-up, user-confirmed) — Materials/Utilities/
    # Real Estate had no sector representation at all; without an ETF
    # benchmark these three can never register in daily_briefing's
    # leading-sector ranking bonus or the Relative Strength / Sector Rotation
    # tabs.
    "Materials":       "XLB",
    "Utilities":       "XLU",
    "Real Estate":     "XLRE",
    "Other":           "SPY",
}


def holding_returns(held_data: dict) -> dict[str, float]:
    """6-month total return (%) for each ticker, derived from existing price history."""
    result = {}
    for ticker, data in held_data.items():
        hist = data.get("df") if data.get("df") is not None else data.get("history")
        if hist is None or hist.empty or "Close" not in hist.columns:
            continue
        closes = hist["Close"].dropna()
        if len(closes) < 5:
            continue
        # Guard against a zero opening close — rare but possible with stale
        # yfinance data for delisted / pre-IPO tickers. Returning 0 quietly
        # is preferable to a ZeroDivisionError that takes down the page.
        if float(closes.iloc[0]) <= 0:
            continue
        ret = (closes.iloc[-1] / closes.iloc[0] - 1) * 100
        result[ticker] = round(float(ret), 1)
    return result


def relative_strength_table(
    port_df: pd.DataFrame,
    h_rets: dict[str, float],
    etf_rets: dict[str, float],
) -> pd.DataFrame:
    """
    Build per-holding relative strength vs sector ETF.
    Returns DataFrame with Ticker, Sector, ETF, holding/ETF returns, alpha, and status.
    """
    rows = []
    for _, row in port_df.iterrows():
        ticker = row["Ticker"]
        sector = row["Sector"]
        etf    = SECTOR_ETF.get(sector, "SPY")
        h_ret  = h_rets.get(ticker)
        e_ret  = etf_rets.get(etf)
        if h_ret is None:
            continue
        alpha = round(h_ret - e_ret, 1) if e_ret is not None else None
        if alpha is None:
            status = "—"
        elif alpha >= 5:
            status = "Outperforming ↑"
        elif alpha <= -5:
            status = "Underperforming ↓"
        else:
            status = "In Line ↔"
        rows.append({
            "Ticker":        ticker,
            "Sector":        sector,
            "ETF":           etf,
            "6mo Return (%)": h_ret,
            "ETF Return (%)": e_ret,
            "Alpha (%)":     alpha,
            "Status":        status,
        })
    return pd.DataFrame(rows)


# ── Real-Sector Benchmark Tilt (vs. S&P 500) ──────────────────────────────────
# Separate, parallel taxonomy from TICKER_SECTORS above. TICKER_SECTORS's 13
# thematic labels (Consumer Tech, AI & Cloud, ...) don't map 1:1 onto real
# GICS sectors — e.g. "Consumer Tech" mixes AAPL (real: Technology), AMZN
# (Consumer Discretionary), NFLX (Communication Services) — so comparing
# against a real market benchmark needs each ticker's actual provider-reported
# sector, not the curated thematic bucket. That real sector is already fetched
# for every held ticker (bundle_loader.py sets loaded_data[ticker]["sector"]
# from the provider's raw .info["sector"]) but normally discarded in favor of
# TICKER_SECTORS by resolve_sector() — reused here for free, zero new fetches.

# S&P 500 GICS sector weights. Source: iShares Core S&P 500 ETF (IVV) product
# page, "Sector" table, "% of Market Value as of Nov 12, 2026" (refreshed
# 2026-11-14; the English Wikipedia "S&P 500" article, which cites this same
# iShares page, still showed its 2026-08-12 list). IVV's table also has a 0.08%
# "Cash and/or Derivatives" row, so the 11 sectors sum to 99.92. Prior snapshots: 2026-08-12 (Wikipedia,
# refreshed 2026-09-07) and 2026-07-01. Yahoo's `funds_data.sector_weightings`
# for SPY / VOO was probed 2026-11-14 as a live alternative and rejected: its
# Morningstar-style sectors put Technology at 38.23% (SPY) and 40.48% (VOO) vs
# GICS 36.13%. Static reference data (no live
# benchmark-weight source exists in the provider layer) — refresh
# periodically (every 6-12 months) since it will silently drift stale
# otherwise. NOT a decision threshold (never gates), so it stays here next to
# SECTOR_ETF rather than in constants.py, matching the _SECTOR_PROFILES
# precedent above.
# Shelf life: registered in stock_analyzer/reference_shelf.py — update its as_of date when you refresh this list.
SP500_SECTOR_WEIGHTS = {
    "Information Technology":  36.13,
    "Financials":              12.49,
    "Health Care":             10.37,
    "Consumer Discretionary":   9.52,
    "Communication Services":   8.88,   # iShares labels it "Communication"
    "Industrials":              8.21,
    "Consumer Staples":         5.08,
    "Energy":                   3.57,
    "Utilities":                2.10,
    "Real Estate":              1.84,
    "Materials":                1.73,
}
# Shown under the 🥧 Portfolio Overview tilt chart. Update it in the SAME edit as the
# dict above (and reference_shelf.py's as_of) so the screen never names a stale source.
SP500_SECTOR_WEIGHTS_SOURCE = "iShares Core S&P 500 ETF (IVV) sector table, as of 2026-11-12"

# Normalizes a provider's raw .info["sector"] string (Yahoo/Morningstar-style
# naming differs from GICS-11 naming in several cases) onto the GICS-11 keys
# above. Verify against this app's actual live sector_cache/_last_held_data
# values post-deploy — anything not covered here falls through to "Other"
# (visible, never silently miscounted), so an incomplete alias list degrades
# gracefully rather than producing a wrong bucket.
_PROVIDER_SECTOR_ALIASES = {
    "technology":              "Information Technology",
    "information technology":  "Information Technology",
    "financial services":      "Financials",
    "financials":              "Financials",
    "communication services":  "Communication Services",
    "consumer cyclical":       "Consumer Discretionary",
    "consumer discretionary":  "Consumer Discretionary",
    "healthcare":              "Health Care",
    "health care":             "Health Care",
    "industrials":             "Industrials",
    "consumer defensive":      "Consumer Staples",
    "consumer staples":        "Consumer Staples",
    "energy":                  "Energy",
    "utilities":               "Utilities",
    "basic materials":         "Materials",
    "materials":               "Materials",
    "real estate":             "Real Estate",
}


def _normalize_provider_sector(raw: str | None) -> str:
    """Maps a raw provider sector string onto a GICS-11 key, or 'Other' when
    unmapped/blank — mirrors the UNCLASSIFIED_SECTOR catch-all convention."""
    key = str(raw or "").strip().lower()
    return _PROVIDER_SECTOR_ALIASES.get(key, UNCLASSIFIED_SECTOR)


def real_sector_exposure(port_df: pd.DataFrame, loaded_data: dict) -> pd.DataFrame:
    """Sector exposure keyed by each ticker's REAL provider-reported sector
    (GICS-11-normalized), not the curated TICKER_SECTORS thematic label used
    by sector_exposure(). Same output shape as sector_exposure()."""
    if port_df.empty:
        return pd.DataFrame()
    df = port_df[["Ticker", "Market Value"]].copy()
    df["Sector"] = df["Ticker"].map(
        lambda t: _normalize_provider_sector((loaded_data.get(t) or {}).get("sector"))
    )
    return (
        df.groupby("Sector")["Market Value"]
        .sum()
        .reset_index()
        .rename(columns={"Market Value": "Value"})
        .assign(Pct=lambda d: (d["Value"] / d["Value"].sum() * 100).round(1))
        .sort_values("Pct", ascending=False)
    )


# Maps yfinance funds_data.sector_weightings' raw keys (verified via the live
# probe, docs/plans/etf-multi-asset-support.md "Phase 3 data-readiness probe")
# onto the SAME GICS-11 target vocabulary _PROVIDER_SECTOR_ALIASES already
# uses, so the ETF look-through readout and the stock real-sector readout can
# never disagree on a sector's name. Deliberately a SEPARATE dict from
# _PROVIDER_SECTOR_ALIASES rather than merged into it: the two source
# vocabularies differ in naming convention (yfinance funds_data uses
# snake_case/compound single-token keys like "realestate", vs .info["sector"]'s
# space-separated strings like "real estate") — an explicit 1:1 mapping here is
# safer than a shared string-normalization step across two different provider
# conventions. Any key not listed here falls through to UNCLASSIFIED_SECTOR —
# visible, never silently miscounted (ETF-support Phase 3a).
_ETF_LOOKTHROUGH_SECTOR_ALIASES = {
    "technology":              "Information Technology",
    "financial_services":      "Financials",
    "consumer_cyclical":       "Consumer Discretionary",
    "consumer_defensive":      "Consumer Staples",
    "communication_services":  "Communication Services",
    "basic_materials":         "Materials",
    "realestate":              "Real Estate",
    "utilities":               "Utilities",
    "industrials":             "Industrials",
    "energy":                  "Energy",
    "healthcare":              "Health Care",
}


def _normalize_etf_lookthrough_sector(raw: str | None) -> str:
    """Maps a raw yfinance funds_data.sector_weightings key onto a GICS-11
    key, or UNCLASSIFIED_SECTOR when unmapped/blank."""
    key = str(raw or "").strip().lower()
    return _ETF_LOOKTHROUGH_SECTOR_ALIASES.get(key, UNCLASSIFIED_SECTOR)


def real_sector_exposure_with_lookthrough(port_df: pd.DataFrame, loaded_data: dict) -> pd.DataFrame:
    """Like real_sector_exposure(), but a held ETF's market value is split
    FRACTIONALLY across GICS-11 buckets per its real
    etf_lookthrough["sector_weightings"], instead of collapsing an ETF into a
    single "Other" bucket the way real_sector_exposure() does for any ticker
    whose .info["sector"] is blank/unmapped.

    A stock holding (asset_type != "etf") is handled EXACTLY as
    real_sector_exposure() does — reuses the same _normalize_provider_sector
    alias table, contributing its full market value to one GICS bucket — so
    the two functions agree byte-for-byte on a stock-only portfolio.

    A held ETF whose etf_lookthrough is None (fetch failed / not yet fetched)
    or present-but-EMPTY (a bond/no-equity fund, e.g. TLT) contributes ZERO to
    every GICS bucket — explicitly excluded, never defaulted to any bucket
    (including "Other") and never read as "diversified". A None/missing
    etf_lookthrough NEVER flows into the numeric tally as a NaN — it is
    skipped outright before any arithmetic.

    Awareness-only (ETF-support Phase 3a) — does NOT touch sector_exposure(),
    resolve_sector(), TICKER_SECTORS, or SECTOR_CEILING, the curated taxonomy
    the hard concentration gate reads. Same output shape as
    real_sector_exposure(): columns Sector / Value / Pct, sorted by Pct desc.
    """
    if port_df.empty:
        return pd.DataFrame()
    tally: dict[str, float] = {}
    for _, row in port_df[["Ticker", "Market Value"]].iterrows():
        ticker = row["Ticker"]
        mv = float(row["Market Value"])
        # Two-arg .get(key, {}) deliberately, not `.get(key) or {}` — loaded_data
        # never stores an explicit None value for a present ticker key (it's
        # either a real bundle or the key is absent entirely), so the two-arg
        # default preserves the same offline-sentinel discipline the rest of
        # this codebase uses (see OFFLINE_SENTINEL_COLLAPSE in
        # scripts/check_antipatterns.py).
        bundle = loaded_data.get(ticker, {})
        if bundle.get("asset_type") == asset_type.ASSET_TYPE_ETF:
            lookthrough = bundle.get("etf_lookthrough")
            if not lookthrough:
                continue  # None (fetch failed) -- contribute nothing, ever
            weightings = lookthrough.get("sector_weightings", {})
            if not weightings:
                continue  # present-but-empty (bond fund) -- contribute nothing
            for raw_key, weight in weightings.items():
                if weight is None:
                    continue
                gics = _normalize_etf_lookthrough_sector(raw_key)
                tally[gics] = tally.get(gics, 0.0) + mv * float(weight)
        else:
            gics = _normalize_provider_sector(bundle.get("sector"))
            tally[gics] = tally.get(gics, 0.0) + mv

    if not tally:
        return pd.DataFrame()
    df = pd.DataFrame({"Sector": list(tally.keys()), "Value": list(tally.values())})
    total = df["Value"].sum()
    df["Pct"] = (df["Value"] / total * 100).round(1) if total else 0.0
    return df.sort_values("Pct", ascending=False).reset_index(drop=True)


def _etf_lookthrough_holdings(bundle: dict) -> list[dict]:
    """Safely extract a held ETF's top_holdings list from its bundle, or []
    when unavailable -- fetch failed / never fetched (`etf_lookthrough is
    None`) or a fund with no equity constituents (a bond ETF, present-but-
    empty `top_holdings`). Same offline-sentinel discipline as
    `real_sector_exposure_with_lookthrough`'s inline handling above: neither
    case raises or fabricates a number, both simply contribute nothing.
    Shared here so `combined_name_exposure` doesn't duplicate the same
    None/empty-checking shape a second time.
    """
    lookthrough = bundle.get("etf_lookthrough")
    if not lookthrough:
        return []
    # Two-arg .get(key, []) deliberately, not `.get(key) or []` -- when
    # etf_lookthrough is truthy (fetch succeeded), top_holdings is always a
    # real list (empty for a bond/no-equity fund, never an explicit None), so
    # the two-arg default preserves the same offline-sentinel discipline
    # real_sector_exposure_with_lookthrough's own comment above documents.
    return lookthrough.get("top_holdings", [])


def combined_name_exposure(port_df: pd.DataFrame, loaded_data: dict) -> list[dict]:
    """For every ticker that appears EITHER as a direct holding OR as a
    top-10 constituent of a held ETF, compute combined (direct + look-through)
    exposure as a % of the book, and flag when that combined figure crosses
    SINGLE_NAME_CEILING (ETF-support Phase 3b).

    loaded_data: ticker -> bundle dict, same shape `build_portfolio_df`'s
    caller already has -- a held ETF's bundle["etf_lookthrough"]["top_holdings"]
    is read via `_etf_lookthrough_holdings` above.

    Returns a list of dicts, one per ticker with any combined exposure > 0,
    sorted by combined exposure descending:
        {
            "ticker": str,
            "direct_pct": float,       # 0.0 if not held directly
            "lookthrough_pct": float,  # summed look-through contribution across every held ETF that lists this ticker
            "combined_pct": float,     # direct_pct + lookthrough_pct
            "over_ceiling": bool,      # combined_pct >= SINGLE_NAME_CEILING
            "via_etfs": list[str],     # held ETF ticker(s) contributing look-through exposure, [] if none
        }

    A non-ETF row contributes only its own market value / total book value to
    its OWN ticker's direct_pct -- never look-through exposure to anything
    else. An ETF row with no usable `etf_lookthrough` data (None, or present
    but empty top_holdings) contributes zero look-through exposure without
    raising or fabricating a reading -- awareness-only, this function never
    gates and is never read by risk_advisor's single_name_concentration check.
    Percentages are rounded to 1 decimal, matching this codebase's convention
    for these figures. total_book_value reuses the same `port_df["Market
    Value"].sum()` denominator `sector_exposure`/`real_sector_exposure` use.
    """
    if port_df.empty:
        return []
    total = float(port_df["Market Value"].sum())
    if not total:
        return []

    direct_pct: dict[str, float] = {}
    lookthrough_pct: dict[str, float] = {}
    via_etfs: dict[str, list[str]] = {}

    for _, row in port_df[["Ticker", "Market Value"]].iterrows():
        ticker = row["Ticker"]
        mv = float(row["Market Value"])
        direct_pct[ticker] = direct_pct.get(ticker, 0.0) + mv / total * 100

        bundle = loaded_data.get(ticker, {})
        if bundle.get("asset_type") != asset_type.ASSET_TYPE_ETF:
            continue
        for holding in _etf_lookthrough_holdings(bundle):
            constituent = holding.get("ticker")
            weight = holding.get("weight")
            if not constituent or weight is None:
                continue
            lookthrough_pct[constituent] = (
                lookthrough_pct.get(constituent, 0.0) + mv * float(weight) / total * 100
            )
            names = via_etfs.setdefault(constituent, [])
            if ticker not in names:
                names.append(ticker)

    rows = []
    for t in set(direct_pct) | set(lookthrough_pct):
        d_pct = round(direct_pct.get(t, 0.0), 1)
        l_pct = round(lookthrough_pct.get(t, 0.0), 1)
        combined_pct = round(direct_pct.get(t, 0.0) + lookthrough_pct.get(t, 0.0), 1)
        if combined_pct <= 0:
            continue
        rows.append({
            "ticker": t,
            "direct_pct": d_pct,
            "lookthrough_pct": l_pct,
            "combined_pct": combined_pct,
            "over_ceiling": combined_pct >= SINGLE_NAME_CEILING,
            "via_etfs": sorted(via_etfs.get(t, [])),
        })
    rows.sort(key=lambda r: r["combined_pct"], reverse=True)
    return rows


def sector_benchmark_tilt(real_sector_df: pd.DataFrame) -> pd.DataFrame:
    """Portfolio real-sector % vs. SP500_SECTOR_WEIGHTS, outer-joined so a
    benchmark sector held at 0% still shows a negative tilt. Tilt = portfolio
    pct − benchmark pct. Diagnostic only — never gates."""
    port_pcts = dict(zip(real_sector_df.get("Sector", []), real_sector_df.get("Pct", [])))
    sectors = sorted(set(port_pcts) | set(SP500_SECTOR_WEIGHTS))
    rows = [
        {
            "Sector":         s,
            "Portfolio Pct":  round(port_pcts.get(s, 0.0), 1),
            "Benchmark Pct":  round(SP500_SECTOR_WEIGHTS.get(s, 0.0), 2),
            "Tilt":           round(port_pcts.get(s, 0.0) - SP500_SECTOR_WEIGHTS.get(s, 0.0), 1),
        }
        for s in sectors
    ]
    return pd.DataFrame(rows).sort_values("Tilt", ascending=False)


# ── Correlation & Diversification ─────────────────────────────────────────────

# CORR_MIN_OBS_TRUSTED now lives in constants.py (moved 2026-10-12, value
# unchanged -- see its comment there for why it stopped being a display-only
# floor). It is imported into THIS module's namespace on purpose:
# `correlation_sample_state` reads the module global at call time, so
# `monkeypatch.setattr(portfolio, "CORR_MIN_OBS_TRUSTED", ...)` keeps working
# and `portfolio.CORR_MIN_OBS_TRUSTED` stays a valid public name.
# (imported at the top of this file, in the constants import list)


CORR_SAMPLE_TRUSTED, CORR_SAMPLE_THIN, CORR_SAMPLE_UNKNOWN = "trusted", "thin", "unknown"


def correlation_sample_state(corr_coverage) -> str:
    """The ONE answer to "is the correlation sample thin?" -- every gate,
    label, caption and persisting site must route through this rather than
    comparing `n_obs` to `CORR_MIN_OBS_TRUSTED` itself (five copies had
    drifted on None / np.int64 / bool).

    Returns one of three states, never raises:
      - CORR_SAMPLE_UNKNOWN -- `corr_coverage` is not a dict, `n_obs` is
        missing, is a bool / np.bool_ (True/False are int subclasses and
        would read as 1/0), or is not a `numbers.Integral` (None, str, NaN
        and `25.0` are all rejected). An unusable reading is NEVER "thin".
      - CORR_SAMPLE_THIN    -- a real measured `n_obs` below the floor.
      - CORR_SAMPLE_TRUSTED -- a real measured `n_obs` at or above the floor.

    The floor is read from the module global at call time.
    """
    try:
        if not isinstance(corr_coverage, dict):
            return CORR_SAMPLE_UNKNOWN
        n_obs = corr_coverage.get("n_obs")
        if isinstance(n_obs, (bool, np.bool_)) or not isinstance(n_obs, numbers.Integral):
            return CORR_SAMPLE_UNKNOWN
        if int(n_obs) < CORR_MIN_OBS_TRUSTED:
            return CORR_SAMPLE_THIN
        return CORR_SAMPLE_TRUSTED
    except Exception:
        return CORR_SAMPLE_UNKNOWN


def _close_series_map(held_data: dict) -> dict:
    """{ticker: Close series} — the inputs the correlation matrix is built from.

    No longer feeds the matrix: since CorrYoung C1 `correlation_matrix` and
    `correlation_coverage` both read held_data through `corr_window`, which
    classifies the same inputs once for both. Kept as the plain raw-Close view.
    """
    series = {}
    for ticker, data in held_data.items():
        hist = data.get("df") if data.get("df") is not None else data.get("history")
        if hist is not None and not hist.empty and "Close" in hist.columns:
            series[ticker] = hist["Close"]
    return series


def correlation_matrix(held_data: dict) -> pd.DataFrame:
    """Build a daily-return correlation matrix from held_data price histories.

    Delegates to `corr_window.corr_matrix` (CorrYoung C1). A holding with fewer
    than `CORR_MIN_OBS_TRUSTED` daily returns is LEFT OUT (it is not a matrix
    column, so `correlation_unchecked` names it) and each pair of the others is
    measured on its own shared dates, instead of the old listwise cut that
    shrank every pair to the youngest holding's few days. An aligned book gives
    the same matrix as before. Empty DataFrame when fewer than 2 holdings are
    usable or counted.
    """
    return corr_window.corr_matrix(held_data, min_returns=CORR_MIN_OBS_TRUSTED)


def correlation_coverage(held_data: dict) -> dict | None:
    """How much data `correlation_matrix()` actually had to work with.

    Delegates to `corr_window.corr_coverage`: awareness/diagnostic, computes no
    correlation. Returns None on the PRIMARY empty-matrix condition (fewer than 2
    usable histories). Two counted histories with disjoint date indexes, or fewer
    than 2 counted holdings, yield a coverage dict (with `n_obs == 0`) but an
    empty or all-NaN matrix, so empty-matrix is a strict superset of `None`.

    `n_obs` is the FEWEST daily returns shared by any measured pair of counted
    holdings (equal to the old listwise count on an aligned book);
    `n_obs_max` the most; `left_out` names the holdings not measured (young or
    unpriced); `n_tickers` / `shortest_*` / `longest_len` / `lengths` still
    describe every holding with usable prices.

    See also `correlation_unchecked()` below, a DIFFERENT diagnostic: this
    function describes the INPUTS (`held_data`) and is structurally blind to a
    ticker whose history failed to load at all (it never reaches `held_data`
    in the first place); `correlation_unchecked` instead names which held
    tickers are actually missing from the MATRIX itself.
    """
    return corr_window.corr_coverage(held_data, min_returns=CORR_MIN_OBS_TRUSTED)


def correlation_unchecked(corr_df, held_tickers) -> "list[str] | None":
    """Which HELD tickers are missing from `corr_df`'s columns — i.e. could
    not be checked for a correlated-pair/cluster add-pause this run.

    DECISION-ADJACENT, not merely diagnostic: this is read by the G-25/G-26
    add-pause disclosure caption (pair_add_gate.unchecked_disclosure) so the
    owner is told when a priced, add-eligible holding's pairing could not be
    evaluated because its PARTNER never entered the matrix (an unpriceable
    ticker is never an add candidate itself — see pair_add_gate.py's module
    docstring for the full defect shape). This function never suppresses
    anything itself; it only names the gap.

    `corr_window` (feeding `correlation_matrix`) drops any held ticker whose
    price history is `None`, empty, or lacks a `Close` column, and LEAVES OUT
    a holding with fewer than `CORR_MIN_OBS_TRUSTED` daily returns — that
    ticker simply never becomes a `corr_df` column, so it is listed here. A
    missing held ticker here means its correlation to every other holding is
    unmeasured this run (`corr_coverage["left_out"]` says why).

    Returns
    -------
    None  -- `corr_df` is None/empty, `held_tickers` is None, the normalized
             held set is empty (nothing left to vacuously pass — see below),
             or anything raises (couldn't check — fail-open elsewhere,
             disclose here).
    []    -- every held ticker (uppercased, de-duplicated, blanks dropped) is
              present among `corr_df.columns`.
    list  -- sorted, de-duplicated, uppercase held tickers absent from the
              matrix. A matrix column that isn't held is ignored — this only
              ever reports on HELD tickers.

    An empty normalized held set (`held_tickers=[]`, or entries that are all
    blank/whitespace) returns `None`, not `[]` — a prior version returned `[]`
    here ("vacuously, every held ticker is present"), which would wrongly let
    `correlation_claim_verified()` below treat "nothing to check" as "checked,
    clean". Unreachable from Home in practice (this only runs when `held_data`
    is non-empty), but a pure function's contract shouldn't depend on who
    currently calls it.

    Known limitations, deliberately out of scope here (do not read a `[]`
    result as "every pairing was reliably measured"):
      - a ticker that IS a matrix column but whose correlations are all NaN
        (e.g. a zero-variance/cash-like series) reads as checked, not
        unchecked — flagging that too would risk a permanent caption on a
        benign holding. Since 2026-10-13 such a ticker is DISCLOSED instead by
        `correlation_flat()` (which never blocks verification), and a matrix
        whose flat names leave no finite pair gets no diversification score;
      - partial per-pair NaNs (ticker present, but one specific pairing
        unreliable) are not detected at all — this function only reports
        whole-ticker absence from the matrix.
    """
    try:
        if corr_df is None or getattr(corr_df, "empty", True):
            return None
        if held_tickers is None:
            return None
        held = {str(t).strip().upper() for t in held_tickers if str(t).strip()}
        if not held:
            return None
        cols = {str(c).strip().upper() for c in corr_df.columns}
        return sorted(held - cols)
    except Exception:
        return None


def correlation_flat(corr_df, held_tickers, corr_coverage) -> "list[str] | None":
    """Which HELD tickers are in `corr_df` but carry NO correlation at all
    because their price never moved over the shared sample (zero variance —
    e.g. a constant-NAV fund). DISCLOSURE ONLY (owner decision 2026-10-13):
    such a holding is left out of the diversification average (its pairs are
    NaN, and `diversification_score` skips NaN pairs) and is named on screen,
    but it does NOT by itself block `correlation_claim_verified` — a benign
    cash-like holding must not pin the book to "Check Incomplete" forever,
    the cost `correlation_unchecked`'s docstring records as the reason it
    never flagged these. If the flat names leave no finite pair at all,
    `diversification_score` returns no score, which withholds on its own.

    Detection: a column's own diagonal is NaN. With at least 2 shared
    returns that means zero variance (a moving series correlates 1.0 with
    itself); below that every diagonal is NaN, so the question can't be
    answered and this returns None rather than calling every holding flat.

    Returns
    -------
    None -- `corr_df` None/empty, `held_tickers` None/blank, the sample size
            unknown or below 2 shared returns, or anything raises.
    []   -- checked, no held ticker in the matrix is flat.
    list -- sorted, de-duplicated, uppercase held tickers whose diagonal is
            NaN. Tickers absent from the matrix are `correlation_unchecked`'s
            business, never reported here.
    """
    try:
        if corr_df is None or getattr(corr_df, "empty", True):
            return None
        if held_tickers is None:
            return None
        held = {str(t).strip().upper() for t in held_tickers if str(t).strip()}
        if not held:
            return None
        n_obs = corr_coverage.get("n_obs") if isinstance(corr_coverage, dict) else None
        # numbers.Integral, matching correlation_sample_state (an np.int64
        # count must not silently drop the disclosure). No separate bool
        # guard: True/False are below 2 and already return None here.
        if not isinstance(n_obs, numbers.Integral) or int(n_obs) < 2:
            return None
        flat = set()
        for c in corr_df.columns:
            name = str(c).strip().upper()
            if name in held and c in corr_df.index:
                v = corr_df.loc[c, c]
                if pd.isna(v):
                    flat.add(name)
        return sorted(flat)
    except Exception:
        return None


def correlation_claim_verified(corr_unchecked, corr_coverage) -> bool:
    """Is a correlation-derived reading trustworthy enough to be PERSISTED
    into a durable record (vs merely disclosed on screen)?

    This is the one rule every *persisting* site should use — **screens
    disclose, records withhold** — and it is deliberately STRICTER than
    F-290's on-screen disclosure (`correlation_unchecked`'s `[]`/`None`/list
    three-state is fine to show live; it is not, by itself, fine to write
    into a weekly ledger that becomes next week's grading baseline).

    Returns `True` only when BOTH:
      - `corr_unchecked` is a `list`/`tuple` of length 0 (every held ticker
        entered the matrix — a `None` here means "couldn't check", and a
        non-empty list means a held ticker's price history never loaded);
      - `corr_coverage` is a dict whose `n_obs` is a real `int` (explicitly
        NOT `bool` — `True`/`False` are `int` subclasses in Python and would
        otherwise silently pass as 1/0) that is `>= CORR_MIN_OBS_TRUSTED`.

    An EMPTY `corr_unchecked` is not, by itself, sufficient to VERIFY — which
    is why the `n_obs` floor is the second condition rather than a nicety. A
    matrix with full coverage but a thin sample (every held ticker present,
    but few or no overlapping trading days) can be well-formed and entirely
    NaN, and `diversification_score`'s `avg_corr … else 0.0` fallback then
    scores it 50 and labels it "Well Diversified" off ZERO real observations —
    with `corr_unchecked == []`, because every ticker genuinely is a column.
    Reproduced in the venv, not hypothetical. Both checks are required
    together; neither alone closes the hazard this guards against.

    Deliberately NOT implemented as `not corr_unchecked` — that reads `None`
    ("couldn't check this run") as "checked, nothing missing", which is the
    exact sentinel-collapse class this module's `None`/`[]`/list contracts
    exist to prevent.

    Never raises: any exception (malformed input, missing key, wrong type)
    returns `False` — refusing to persist is always the safe default here.
    """
    try:
        if not isinstance(corr_unchecked, (list, tuple)):
            return False
        if len(corr_unchecked) != 0:
            return False
        return correlation_sample_state(corr_coverage) == CORR_SAMPLE_TRUSTED
    except Exception:
        return False


def _to_tz_naive(s: pd.Series) -> pd.Series:
    """Drop timezone from a datetime-indexed Series so two series built from
    different providers (tz-aware vs tz-naive) can align on their dates."""
    out = s.dropna().copy()
    idx = out.index
    if isinstance(idx, pd.DatetimeIndex) and idx.tz is not None:
        out.index = idx.tz_localize(None)
    return out


def trim_allocation(ordered, target_dollar: float, denom: float) -> dict:
    """Greedy allocation of a sector-trim target across conviction-ordered names.

    Makes the "Trim first" list ADD UP to the card's headline directive: walk the
    already-conviction-ascending candidates and fully exit the weakest names
    first, partial-trimming the last one to land exactly on `target_dollar`. This
    only DISTRIBUTES a target the engine already computed (`excess_dollar`); it
    never reranks or gates.

    Parameters
    ----------
    ordered : conviction-ascending candidates, each a dict with `ticker`,
              `market_value`, `price` (may be None/0), `pnl_pct`.
    target_dollar : total $ to trim out of the sector (rec's `excess_dollar`).
    denom : the pp denominator the headline uses (`_gd`) so per-name pp sums to
            the headline `excess_pp`.

    Returns {rows, total_allocated, target, shortfall} where each row is
    {ticker, cut_dollar, cut_pp, shares, full, tax_dir}: `full` = exit the whole
    position; `shares` = None when price is missing; `tax_dir` in
    {"gain","loss","flat"} from `pnl_pct`; `shortfall` = target not covered by the
    supplied (scored) names (surface an honest "+$X across other names" note).
    Pure / no I/O.
    """
    rows: list[dict] = []
    try:
        target = float(target_dollar)
    except (TypeError, ValueError):
        target = 0.0
    try:
        d = float(denom)
    except (TypeError, ValueError):
        d = 0.0
    if target <= 0:
        return {"rows": [], "total_allocated": 0.0, "target": max(0.0, target), "shortfall": 0.0}

    remaining = target
    total = 0.0
    eps = 0.01  # sub-cent: treat as fully consumed / fully exited
    for c in (ordered or []):
        if remaining <= eps:
            break
        try:
            mv = float(c.get("market_value") or 0.0)
        except (TypeError, ValueError):
            mv = 0.0
        if mv <= 0:
            continue
        cut = mv if mv <= remaining else remaining
        try:
            price = float(c.get("price") or 0.0)
        except (TypeError, ValueError):
            price = 0.0
        shares = round(cut / price, 2) if price > 0 else None
        try:
            pnl = float(c.get("pnl_pct"))
        except (TypeError, ValueError):
            pnl = 0.0
        tax_dir = "gain" if pnl > 0 else ("loss" if pnl < 0 else "flat")
        rows.append({
            "ticker":     c.get("ticker"),
            "cut_dollar": round(cut),
            "cut_pp":     round(cut / d * 100, 1) if d > 0 else None,
            "shares":     shares,
            "full":       cut >= mv - eps,
            "tax_dir":    tax_dir,
        })
        remaining -= cut
        total     += cut

    return {
        "rows":            rows,
        "total_allocated": round(total),
        "target":          round(target),
        "shortfall":       round(remaining) if remaining > eps else 0.0,
    }


def trailing_return(close, trading_days: int) -> float | None:
    """Trailing % price return over the last `trading_days` bars of a Close series.

    Used to show a held name's RECENT momentum (e.g. 1wk = 5, 1mo = 21) next to
    its composite on the rebalance-plan trim list — the composite already blends a
    technical pillar, but a short-window return is what makes "this name is
    performing better lately" legible. Returns None when history is too short.
    Pure / no I/O.
    """
    try:
        s = pd.Series(close).dropna()
        if len(s) < trading_days + 1:
            return None
        prev = float(s.iloc[-1 - trading_days])
        last = float(s.iloc[-1])
        if prev <= 0:
            return None
        return round((last / prev - 1.0) * 100.0, 1)
    except Exception:
        return None


def portfolio_return_series(port_df: pd.DataFrame, held_data: dict) -> pd.Series | None:
    """The book's weighted daily-RETURN Series (for correlation_to_portfolio).

    The same builder as `risk.compute_portfolio_risk_metrics`
    (`risk_window.book_returns`), so the book-beta window and
    `beta_repair.aligned_beta`'s window are one series by construction: a young
    holding is left out (not truncating the book) and its weight is spread over
    the others. Returns None when insufficient data. Pure / no I/O.
    """
    if port_df is None or port_df.empty or not held_data:
        return None
    series, _cov = _risk_window.book_returns(port_df, held_data)
    return series


def correlation_to_portfolio(
    candidate_close: pd.Series,
    port_returns: pd.Series,
    min_overlap: int = BETA_MIN_RETURNS,
) -> float | None:
    """Pearson correlation of a candidate's daily returns to the BOOK's daily returns.

    This is the data-driven, book-relative diversification read — it supersedes
    the hardcoded, tech-heavy-assuming `_SECTOR_PROFILES` corr values for the
    rebalance card, which are wrong for a book concentrated in a non-tech sector.

    Parameters
    ----------
    candidate_close : the candidate's daily Close price Series (from its bundle `df`).
    port_returns    : the portfolio's weighted daily-RETURN Series (already returns,
                      not prices — built by the caller the same way
                      `compute_portfolio_risk_metrics` builds `port_returns`).
    min_overlap     : minimum overlapping trading days required for a stable read;
                      fewer → return None (surface "n/a", never a noisy estimate).

    Returns the correlation rounded to 2dp in [-1, 1], or None when the candidate
    price history is missing/short or the aligned overlap is below `min_overlap`.
    Pure / no I/O.
    """
    if candidate_close is None or port_returns is None:
        return None
    try:
        cand = _to_tz_naive(pd.Series(candidate_close))
        cand_ret = cand.pct_change(fill_method=None).dropna()
        book_ret = _to_tz_naive(pd.Series(port_returns))
        joined = pd.concat([cand_ret, book_ret], axis=1, join="inner").dropna()
        if len(joined) < max(2, min_overlap):
            return None
        c = joined.iloc[:, 0].corr(joined.iloc[:, 1])
        if c is None or c != c:   # NaN guard (e.g. a flat/zero-variance series)
            return None
        return round(float(c), 2)
    except Exception:
        return None


def expected_beta_after_add(
    current_beta: float | None,
    current_value: float,
    add_dollars: float,
    candidate_beta: float | None,
) -> float | None:
    """Portfolio beta after adding `add_dollars` of a position with `candidate_beta`.

    Mirrors `risk_advisor.py`'s trim-side weighted-average beta formula
    (~line 238, `_new_beta = (beta - w_i*b_i*f) / (1 - w_i*f)`) in the ADDITIVE
    direction instead of the subtractive one: adding a new dollar amount at its
    own beta shifts the portfolio's value-weighted average beta the same way
    removing one does, just with a plus sign.

    Returns None when `current_beta`/`candidate_beta` is None, `current_value`
    is None or <= 0, or the resulting total is <= 0 — never fabricates a number
    from a missing input.
    """
    if current_beta is None or candidate_beta is None:
        return None
    if current_value is None or current_value <= 0:
        return None
    new_total = current_value + add_dollars
    if new_total <= 0:
        return None
    return round((current_beta * current_value + candidate_beta * add_dollars) / new_total, 2)


def classify_book_corr(
    cv,
    diversifier_max: float = REDEPLOY_CORR_DIVERSIFIER_MAX,
    correlated_min: float = REDEPLOY_CORR_CORRELATED_MIN,
) -> str:
    """Classify a candidate's correlation-to-book reading into a display state.

    Shared band logic behind the Rebalancer redeploy card's "correlation to
    your book" label AND the Diversification Advisor ADD card — a candidate
    with the exact same live corr reading must land in the same band on both
    surfaces. `cv` is expected to be a `correlation_to_portfolio()` output
    (float in [-1, 1] or None); any non-finite input (None, NaN, non-numeric)
    is "na" rather than fabricating a band. Pure / no I/O; returns a STATE
    string only — copy/emoji stays with the caller.
    """
    if not isinstance(cv, (int, float)) or math.isnan(cv):
        return "na"
    if cv < diversifier_max:
        return "diversifier"
    if cv >= correlated_min:
        return "correlated"
    return "partial"


def diversification_score(corr_df: pd.DataFrame, weights: dict | None = None) -> dict:
    """
    Score 0–100: 100 = fully uncorrelated, 0 = all positions move in lockstep.
    weights: {ticker: weight_pct} — equal-weight assumed when None.
    Returns score, avg_correlation, and a list of risk pair dicts.

    No finite pair → `score`/`avg_correlation` are None, never a number
    (2026-10-13). This used to fall back to `avg_corr = 0.0` and score exactly
    50.0 — the metric's best possible reading (a long-only book never scores
    above 50) — from ZERO measured pairs. Two ways to get there on a
    non-empty matrix: an all-NaN/too-thin sample (already caught downstream by
    `correlation_claim_verified`'s n_obs floor) and a zero-variance holding
    (a price that never moves, e.g. a constant-NAV fund) whose every pair is
    NaN on a perfectly TRUSTED sample — which no downstream guard caught, so
    a two-holding book with one flat name read "Well Diversified", verified,
    and the Health score rescaled the 0.0 to a perfect 100. NaN pairs are
    skipped, so a flat holding among 3+ names simply drops out of the
    average; see `correlation_flat()` for the disclosure.
    """
    empty = {"score": None, "avg_correlation": None, "risk_pairs": []}
    if corr_df.empty or len(corr_df) < 2:
        return empty

    tickers = corr_df.index.tolist()
    w = {t: float((weights or {}).get(t, 1.0)) for t in tickers}
    total_w = sum(w.values()) or 1.0

    weighted_sum = 0.0
    weight_sum = 0.0
    risk_pairs = []

    for i, t1 in enumerate(tickers):
        for j, t2 in enumerate(tickers):
            if i >= j:
                continue
            c = float(corr_df.loc[t1, t2])
            if np.isnan(c):
                continue
            pair_w = (w[t1] / total_w) * (w[t2] / total_w)
            weighted_sum += c * pair_w
            weight_sum += pair_w
            if c >= CORR_DANGER_PAIRS_THRESHOLD:
                risk_pairs.append({"t1": t1, "t2": t2, "corr": round(c, 2), "level": "danger"})
            elif c >= CORR_HIGH_PAIRS_THRESHOLD:
                risk_pairs.append({"t1": t1, "t2": t2, "corr": round(c, 2), "level": "warning"})

    if not weight_sum:
        # No finite pair at all (see the docstring) — risk_pairs is
        # necessarily [] too, since every NaN pair was skipped above.
        return empty
    avg_corr = weighted_sum / weight_sum
    score = round((1 - avg_corr) / 2 * 100, 1)

    return {
        "score": score,
        "avg_correlation": round(avg_corr, 3),
        "risk_pairs": sorted(risk_pairs, key=lambda x: -x["corr"]),
    }


# ── Diversification Advisor ────────────────────────────────────────────────────

# App Settings (docs/plans/app-settings.md) Commit 3, 2026-09-01 — the
# module-level `_SECTOR_CANDIDATES` dict that used to live here was deleted;
# the diversification candidate roster is now DB-backed (Supabase
# `reference_tables`, key 'sector_candidates') and reached exclusively via
# `stock_analyzer.reference_data.resolve_universe` / `resolve_universe_or_none`.
# These are still the names the app ASSERTS as a sector's representatives when
# it suggests an ADD to reduce concentration — membership is earned by being a
# large, liquid, representative expression of the sector's macro driver, never
# trailing momentum — but that policy now lives in the editorial discipline of
# the ⚙️ App Settings UI (and its `validate_payload` TICKER_SECTORS-match
# check), not in this file. Every ticker in the roster must still have a
# TICKER_SECTORS entry whose value equals the bucket it's placed under; that
# invariant is enforced at save time by `reference_data.validate_payload`.

# Maps a Diversification-Advisor sector to the broad discovery-universe bucket
# (the DB-backed discovery_universe table uses slightly different bucket
# labels). This widens the candidate pool from the fixed roster (~4) to the
# curated universe slice (~20) so the ADD card can surface a better entry the
# roster doesn't list. A sector with no mapping falls back to its roster only.
# Both bucket-label sets this dict is keyed/valued on are LOCKED in the ⚙️ App
# Settings v1 editor (only ticker membership is UI-editable — see the design
# doc's Q3 resolution), so a UI edit can never orphan a key here; a renamed or
# removed bucket stays a reviewed code change.
_DIVERSIFY_TO_DISCOVERY = {
    "Healthcare":     "Healthcare & Biotech",
    "Energy":         "Energy & Materials",
    "Defense":        "Industrials & Defense",
    "Financials":     "Financials",
    "Clean Energy":   "Clean Energy & Utilities",
    "Semiconductors": "Semiconductors",
    "Communications": "Communications & Telecom",
    # Added 2026-09-02 (F-240 follow-up, user-confirmed) — intentional reuse
    # of the SAME bucket Defense already maps to, not a typo; Industrials and
    # Defense share one discovery-universe bucket, same many-to-one pattern
    # as SECTOR_ETF's existing IGV triple-mapping across AI & Cloud/AI & Data/
    # Enterprise Tech.
    "Industrials":    "Industrials & Defense",
    # Added 2026-09-15 (F-274 follow-on, user-confirmed) — intentional reuse
    # of the SAME bucket Clean Energy already maps to, not a typo; same
    # many-to-one pattern as Industrials/Defense above. Live immediately
    # (unlike the sector_candidates roster, which still needs a manual
    # Supabase seed) since diversifying_candidate_pool's discovery-bucket
    # slice is TICKER_SECTORS-filtered — DUK/SO/D/AEP/EXC surface here the
    # moment the "Clean Energy & Utilities" discovery_universe bucket
    # contains them, with no further code change.
    "Utilities":      "Clean Energy & Utilities",
    # EV & Auto and Enterprise Tech have no clean 1:1 discovery-universe bucket
    # (EV names are split across Mega-cap Tech/Consumer & Retail; Enterprise
    # Tech only partially overlaps Software & Cloud) — roster-only is fine,
    # diversifying_candidate_pool() falls back gracefully when unmapped.
}


def diversifying_candidate_pool(
    sector: str,
    held_tickers,
    sector_candidates: "dict[str, list[str]]",
    discovery_universe: "dict[str, list[str]]",
    cap: int = DIVERSIFY_SCAN_CAP,
) -> list[str]:
    """Candidate pool for a diversification ADD, drawn from the broad universe.

    Unions the curated roster (FIRST, so names like V/MA are never dropped by
    the cap) with the sector's discovery-universe bucket, removes already-held
    names, dedupes (case-insensitive, order-preserving), and caps the length so
    the caller's composite-scoring pass stays bounded. Falls back to the roster
    alone when the sector has no discovery bucket. Pure / no I/O — app.py scores
    the returned names and ranks them via `annotate_add_candidates`.

    **Discovery-bucket names are filtered to `TICKER_SECTORS[ticker] == sector`
    (2026-09-12 fix)** — several `_DIVERSIFY_TO_DISCOVERY` entries deliberately
    reuse the SAME discovery bucket for more than one sector (Industrials and
    Defense both map to "Industrials & Defense"), so without this filter the
    same non-held name (e.g. RTX/GD/CAT) could surface under BOTH sectors'
    ADD cards on the same day, and a Defense-classified ticker could appear
    mislabeled under the Industrials card (or vice versa). Since
    `TICKER_SECTORS` assigns each ticker exactly ONE canonical sector, this
    filter both fixes the mislabeling AND naturally deduplicates across cards
    sharing a bucket — a ticker can only pass the filter for the one sector it
    actually belongs to. The ROSTER portion is NOT re-filtered here: it's
    already sector-scoped by construction and `reference_data.validate_payload`
    already enforces `TICKER_SECTORS` agreement on it at save time — this
    filter only closes the gap on the discovery bucket, which has no
    equivalent enforcement. A ticker with no `TICKER_SECTORS` entry at all is
    excluded from every sector's bucket slice rather than included in all of
    them — the safe direction (never shown under a wrong label) at the cost of
    not being shown until it's mapped.

    `sector_candidates` / `discovery_universe` (App Settings, docs/plans/
    app-settings.md): the resolved `sector_candidates` / `discovery_universe`
    payloads, threaded in by the caller (via
    `stock_analyzer.reference_data.resolve_universe`) so this function stays
    pure/testable. REQUIRED, no default — Commit 3 deleted the module-level
    `_SECTOR_CANDIDATES`/`DISCOVERY_UNIVERSE` dicts these used to fall back
    to. Every real caller must pass a resolved payload on success, or an
    explicit `{}` — never a bare `None` — when `resolve_universe` raised
    `ReferenceDataUnavailable`, so the pool legitimately starves to empty
    rather than fabricating candidates from frozen code.
    """
    held = {str(t).upper().strip() for t in (held_tickers or [])}
    roster = sector_candidates.get(sector, [])
    bucket = discovery_universe.get(_DIVERSIFY_TO_DISCOVERY.get(sector, ""), [])
    seen: set = set()
    pool: list[str] = []
    for t in roster:
        tu = str(t).upper().strip()
        if tu and tu not in held and tu not in seen:
            seen.add(tu)
            pool.append(tu)
    for t in bucket:
        tu = str(t).upper().strip()
        if tu and tu not in held and tu not in seen and TICKER_SECTORS.get(tu) == sector:
            seen.add(tu)
            pool.append(tu)
    return pool[:max(0, cap)]

# How correlated each sector is to a typical tech-heavy portfolio (lower = better diversifier)
_SECTOR_PROFILES = {
    "Healthcare":      {"corr": 0.15, "why": "counter-cyclical, FDA/drug-cycle driven — moves independently of tech"},
    "Energy":          {"corr": 0.10, "why": "oil-price and geopolitics driven — near-zero correlation to semiconductors"},
    "Defense":         {"corr": 0.12, "why": "government budget driven — orthogonal to rate-sensitive tech growth stocks"},
    "Communications":  {"corr": 0.20, "why": "rate-sensitive, dividend-defensive telecom — closer to utilities than growth tech"},
    "Financials":      {"corr": 0.35, "why": "benefits when rates rise — inverse to your growth-tech book"},
    "EV & Auto":       {"corr": 0.40, "why": "rate- and commodity-cycle driven, consumer-discretionary — distinct from the software/AI cycle"},
    # Added 2026-09-02 (F-240 follow-up, user-confirmed) — already had full
    # SECTOR_ETF/_SECTOR_IMPACT/TICKER_SECTORS support from 2026-08-21; this
    # entry plus the _DIVERSIFYING_SECTORS addition below make it a genuine
    # ADD recommendation, not silent dead plumbing.
    "Industrials":     {"corr": 0.35, "why": "capex/backlog cyclical — tracks broader economic growth similar to Financials/EV & Auto, a real diversifier from the AI/semis-specific cycle though not a defensive one"},
    "Enterprise Tech": {"corr": 0.45, "why": "legacy enterprise IT/capex cycle — more value-oriented than AI/Cloud growth names"},
    # corr and `why` both UNCHANGED by the 2026-08-17 roster re-seed, which
    # dropped two sub-scale names but kept the sector meaning renewables — so
    # "policy/subsidy driven" still describes what's in it. (An earlier attempt
    # re-pointed this sector at regulated utilities and would have made this
    # text describe names the sector no longer held; reverted before shipping.)
    "Clean Energy":    {"corr": 0.28, "why": "policy/subsidy driven — moderate diversification from pure tech"},
    "Consumer Tech":   {"corr": 0.58, "why": "still tech but consumer-facing — partial diversification"},
    "Semiconductors":  {"corr": 0.65, "why": "same AI/compute cycle as AI & Cloud / AI & Data — not a genuine diversifier"},
    "Cybersecurity":   {"corr": 0.65, "why": "SaaS/enterprise-software spend cycle — correlated with the AI & Cloud / AI & Data cluster"},
    "AI & Cloud":      {"corr": 0.72, "why": "highly correlated to existing tech — limited diversification benefit"},
    "AI & Data":       {"corr": 0.68, "why": "correlated to AI/semiconductor cycle — limited benefit if already tech-heavy"},
    # Added 2026-09-02 (F-240 follow-up, user-confirmed) — Materials/Utilities/
    # Real Estate had no sector representation at all. NOT added to
    # _DIVERSIFYING_SECTORS below — that's a separate, not-yet-made policy
    # call on whether the app actively recommends these as ADD suggestions,
    # same deliberate not-yet-recommended state as Semiconductors/
    # Cybersecurity/Consumer Tech/AI & Cloud/AI & Data above.
    "Materials":       {"corr": 0.30, "why": "commodity/industrial-input driven — tracks global growth cyclicals, a genuine but moderate diversifier from the AI/semis cycle"},
    "Utilities":       {"corr": 0.15, "why": "regulated, rate-sensitive bond-proxy — defensive and counter-cyclical like Healthcare, decoupled from the growth-tech cycle"},
    "Real Estate":     {"corr": 0.22, "why": "rate-sensitive income real estate — shares Utilities' duration risk but a distinct property cycle, a real diversifier from tech"},
}

# Sectors that genuinely diversify a tech-heavy portfolio, in priority order.
# Semiconductors and Cybersecurity are deliberately excluded (see _SECTOR_PROFILES
# "why") despite having a profile — same treatment as Consumer Tech/AI & Cloud/AI & Data.
_DIVERSIFYING_SECTORS = [
    "Healthcare", "Energy", "Defense", "Communications",
    "Financials", "EV & Auto", "Enterprise Tech", "Clean Energy",
    # Added 2026-09-02 (F-240 follow-up, user-confirmed) — already has full
    # SECTOR_ETF/_SECTOR_IMPACT/TICKER_SECTORS support from 2026-08-21, and
    # now has a sector_candidates roster too, so it's ready to be a genuine
    # ADD recommendation rather than silent dead plumbing.
    "Industrials",
    # Added 2026-09-15 (F-274 follow-on, user-confirmed) — the best
    # defensive-diversifier profile in this table (corr 0.15, tied with
    # Healthcare) had classification (TICKER_SECTORS, SECTOR_ETF,
    # _SECTOR_PROFILES) since 2026-08-21 but was never made a genuine ADD
    # recommendation. RATE_SENSITIVITY and the _SECTOR_SHOCKS stress-scenario
    # gap (all 6 scenarios) were closed the same day (F-274). Still needs a
    # `sector_candidates` roster seeded in Supabase (Industrials precedent,
    # commit `ee0e0f6`) before diversifying_candidate_pool's roster slice
    # returns names for this sector -- the discovery-bucket slice
    # (_DIVERSIFY_TO_DISCOVERY below) is live immediately, TICKER_SECTORS-
    # filtered, so this is NOT inert: DUK/SO/D/AEP/EXC are already reachable
    # via "Clean Energy & Utilities" once that discovery bucket contains them.
    "Utilities",
]


def beta_diversifying_sectors(
    corr_max: float = REDEPLOY_CORR_DIVERSIFIER_MAX,
) -> list[str]:
    """Sectors from `_DIVERSIFYING_SECTORS` whose `_SECTOR_PROFILES` corr is
    below `corr_max` -- the subset genuinely useful as a BETA-repair lever
    (beta_repair.py's candidate ranker), not just a general sector-tilt
    diversifier. A sector that only weakly diversifies the book on lockstep
    correlation is a weaker beta lever too, so this reuses the SAME corr
    threshold (`REDEPLOY_CORR_DIVERSIFIER_MAX`) the Rebalancer redeploy card
    and Diversification ADD card already classify a "genuine diversifier" by,
    rather than inventing a second threshold for the same concept.

    Order preserved from `_DIVERSIFYING_SECTORS`. Utilities joins this set
    automatically once/if added to `_DIVERSIFYING_SECTORS` (its
    `_SECTOR_PROFILES` corr of 0.15 already clears this bar) -- no code
    change needed here when that ships. Pure, no I/O.
    """
    return [
        s for s in _DIVERSIFYING_SECTORS
        if _SECTOR_PROFILES.get(s, {}).get("corr", 1.0) < corr_max
    ]


def diversification_recommendations(
    port_df: pd.DataFrame,
    corr_df: pd.DataFrame,
    div_result: dict,
    sector_candidates: "dict[str, list[str]]",
    discovery_universe: "dict[str, list[str]]",
    portfolio_value: float = 50_000.0,
    *,
    corr_coverage,
) -> list[dict]:
    """
    Returns structured REDUCE, PAIR_RISK, and ADD recommendation dicts.
    Each dict carries all data needed to render an advisor card in app.py.

    `sector_candidates` / `discovery_universe` (App Settings, docs/plans/
    app-settings.md): REQUIRED, no default — threaded straight through to
    `diversifying_candidate_pool`, see that function's docstring for the
    resolved-payload contract (a resolved payload on success, or an explicit
    `{}` on an unavailable resolution — never a bare `None`).

    `corr_coverage` (audit A-H2): REQUIRED, keyword-only, NO default -- a
    caller that forgets it must raise TypeError rather than silently pass
    None. It is `correlation_coverage()`'s dict for the matrix `div_result`
    was built from. A danger-tier pair whose sample is not trusted
    (`correlation_sample_state` != TRUSTED -- thin, or unknown) is CONVERTED
    to a `PAIR_RISK_WITHHELD` info rec instead of a PAIR_RISK "trim the
    weaker" SELL call: at n_obs=2 any two same-direction names correlate at
    exactly 1.0, and a realised sale must not rest on that. Withholds on
    SAMPLE SIZE ONLY -- deliberately not on `corr_unchecked` (a missing,
    unrelated holding does not make the A x B reading less sound).
    `risk_pairs`, REDUCE and ADD recs are untouched. Pass None only when
    `div_result` carries no pairs.
    """
    recs = []
    _sample = correlation_sample_state(corr_coverage)
    if port_df.empty:
        return recs

    held_tickers = set(port_df["Ticker"].tolist())
    sec_exp = sector_exposure(port_df)
    sector_pcts = dict(zip(sec_exp["Sector"], sec_exp["Pct"]))
    # RiskAdvisorElevatedVsRoom: the sector's RAW share rides on each REDUCE rec as
    # `current_pct_raw` (None when it can't be read: the unclassified bucket, or a frame
    # with no readable market value), so the card prints the same number the advisor does.
    _raw_div = _concentration_band.raw_sector_pcts(port_df)

    # ── REDUCE: overweight sectors ────────────────────────────────────────────
    for sector, pct in sector_pcts.items():
        if pct > SECTOR_REDUCE_TRIGGER:
            # SecTrig (owner decision 2026-11-03, option a): the card is an
            # EARLY AWARENESS signal at SECTOR_REDUCE_TRIGGER, so its size is
            # the trim that brings the sector back UNDER the trigger -- not
            # down to SINGLE_NAME_CEILING (a single-NAME cap, not a sector
            # target). WHEN it fires is unchanged (pct > trigger above).
            target_pct = SECTOR_REDUCE_TRIGGER
            # Selling shrinks the book as well as the sector (Pct is the share of
            # held market value), so the share of the book to sell is
            # (S - T) / (1 - T), not S - T: 23.5% -> 20% needs 4.375% of the
            # book, not 3.5% (which would leave it at 20.7%).
            _reduce_frac = (pct - target_pct) / (1 - target_pct / 100)
            reduce_pct = round(_reduce_frac, 1)
            sector_rows = port_df[port_df["Sector"] == sector]
            _n_holdings = int(len(sector_rows))
            # Exclude score-withheld holdings (a fund/ETF or a stock
            # mid-data-outage — see build_portfolio_df's "Score Available")
            # from trim-candidate ranking: their Score is NaN post-fix (was a
            # fabricated neutral 50 before), and neither is a real measure of
            # conviction to rank "weakest" by. Fail-open when the column is
            # absent (a caller-built frame in a test, pre-dating this flag).
            if "Score Available" in sector_rows.columns:
                sector_rows = sector_rows[sector_rows["Score Available"]]
            sector_rows = sector_rows.sort_values("Score")
            weakest = []
            for _, row in sector_rows.head(2).iterrows():
                # Near-stop fact for the card's wording: a gap above 0 and up to
                # POSITION_AT_RISK_GAP_PCT inclusive (the band behind Signals'
                # "within X% of stop"; `stop_proximity.in_at_risk_band`). gap <= 0 is a
                # breach, which Act Today owns; a missing / NaN gap is "unknown", never near.
                _gap = _num_or_none(row.get("Gap to Stop (%)"))
                _near = _stop_proximity.in_at_risk_band(_gap)
                weakest.append({
                    "ticker":  row["Ticker"],
                    # Unrounded: the card prints it via composite_score_text,
                    # which must see 64.6, not a pre-rounded 65.
                    "score":   row["Score"],
                    "signal":  row["Signal"],
                    "pnl_pct": row["P&L (%)"],
                    "weight":  row["Weight (%)"],
                    "gap_to_stop": _gap,
                    "near_stop":   _near,
                    # Exiting this whole name would, by itself, bring the sector
                    # back to or under the trigger.
                    "exit_resolves": bool(_near) and row["Weight (%)"] >= _reduce_frac,
                })
            recs.append({
                "type":            "REDUCE",
                "urgency":         "high" if pct > DIVERSIFY_REDUCE_HIGH_URGENCY_PCT else "medium",
                "sector":          sector,
                "current_pct":     round(pct, 1),
                "current_pct_raw": None if _raw_div is None else _raw_div.get(sector),
                "target_pct":      target_pct,
                "reduce_pct":      reduce_pct,
                "reduce_dollars":  round(portfolio_value * _reduce_frac / 100),
                "weakest_tickers": weakest,
                "n_holdings":      _n_holdings,
                "reason": (
                    f"{sector} is {pct:.1f}% of your portfolio, above the {SECTOR_REDUCE_TRIGGER:.0f}% "
                    f"diversification trigger. "
                    f"Intra-sector correlation means these names move together on the same macro catalyst."
                ),
            })

    # ── PAIR_RISK: highly correlated pairs ────────────────────────────────────
    for rp in div_result.get("risk_pairs", []):
        if rp["level"] != "danger":
            continue
        t1, t2 = rp["t1"], rp["t2"]
        r1 = port_df[port_df["Ticker"] == t1]
        r2 = port_df[port_df["Ticker"] == t2]
        if r1.empty or r2.empty:
            continue
        s1_avail = bool(r1["Score Available"].iloc[0]) if "Score Available" in r1.columns else True
        s2_avail = bool(r2["Score Available"].iloc[0]) if "Score Available" in r2.columns else True
        if not (s1_avail and s2_avail):
            # Conviction (composite score) isn't measurable for at least one
            # member of this pair (a fund/ETF or a stock mid-data-outage —
            # see build_portfolio_df's "Score Available"). There is no
            # honest basis to call either name "weaker," and comparing
            # against / printing a withheld NaN score would fabricate a
            # comparison (previously a fabricated neutral-50 comparison,
            # now a NaN one — neither is real). Per this app's own posture
            # ("recommend nothing rather than recommend wrongly"), skip the
            # pair; its correlation itself is still visible via the
            # correlation matrix / structural scan surfaces.
            continue
        if _sample != CORR_SAMPLE_TRUSTED:
            # Thin / unknown sample: CONVERT, never drop -- the pair is still
            # disclosed (and G-26's add-pause still fires off risk_pairs),
            # but no sale is recommended off a correlation this noisy.
            _n = corr_coverage.get("n_obs") if isinstance(corr_coverage, dict) else None
            recs.append({
                "type":            "PAIR_RISK_WITHHELD",
                "urgency":         "info",
                "t1": t1, "t2": t2,
                "corr":            rp["corr"],
                "withheld_reason": "thin_sample" if _sample == CORR_SAMPLE_THIN else "sample_unknown",
                "n_obs":           int(_n) if _sample == CORR_SAMPLE_THIN else None,
                "min_obs":         CORR_MIN_OBS_TRUSTED,
            })
            continue
        s1, s2 = float(r1["Score"].iloc[0]), float(r2["Score"].iloc[0])
        weaker   = t1 if s1 <= s2 else t2
        stronger = t2 if s1 <= s2 else t1
        wr = port_df[port_df["Ticker"] == weaker].iloc[0]
        recs.append({
            "type":          "PAIR_RISK",
            "urgency":       "high",
            "t1": t1, "t2": t2,
            "corr":          rp["corr"],
            "weaker":        weaker,
            "stronger":      stronger,
            "weaker_score":  round(min(s1, s2), 0),
            "weaker_weight": round(wr["Weight (%)"], 1),
            "weaker_pnl":    round(wr["P&L (%)"], 1),
            "reason": (
                f"**{t1}** and **{t2}** have {rp['corr']:.2f} correlation — "
                f"they move almost in lockstep. Holding both gives the risk of two positions "
                f"but the diversification of one."
            ),
        })

    # ── ADD: underweight diversifying sectors ────────────────────────────────
    for sector in _DIVERSIFYING_SECTORS:
        current_pct = sector_pcts.get(sector, 0.0)
        if current_pct >= DIVERSIFY_ADD_SKIP_PCT:
            continue
        candidates = diversifying_candidate_pool(
            sector, held_tickers,
            sector_candidates=sector_candidates,
            discovery_universe=discovery_universe,
        )
        if not candidates:
            continue
        profile    = _SECTOR_PROFILES.get(sector, {"corr": 0.30, "why": ""})
        target_pct = DIVERSIFY_ADD_TARGET_PCT
        gap_pct    = round(target_pct - current_pct, 1)
        recs.append({
            "type":         "ADD",
            "urgency":      "medium" if current_pct > 0 else "low",
            "sector":       sector,
            "current_pct":  round(current_pct, 1),
            "target_pct":   target_pct,
            "gap_pct":      gap_pct,
            "add_dollars":  round(portfolio_value * gap_pct / 100),
            "corr_to_tech": profile["corr"],
            "why":          profile["why"],
            "candidates":   candidates,
            "reason": (
                f"**{sector}** exposure is only {current_pct:.0f}% — "
                f"this sector is {profile['why']}."
            ),
        })

    return recs


def annotate_add_candidates(
    candidates: list[str],
    quality: dict[str, dict],
    buy_gate: float = COMPOSITE_BUY,
) -> list[dict]:
    """Cross-validate diversification ADD candidates against the stock-quality engine.

    The Diversification Advisor proposes candidate names from a static per-sector
    roster — it answers "which SECTOR is underweight," not "is this NAME a good
    entry." This helper joins each candidate to the SAME composite/signal/R:R the
    Analysis page and Grow Today produce, so the rebalance card and the
    new-position engine give one consistent read instead of two disconnected ones.

    Parameters
    ----------
    candidates : the bare ticker list from a diversification ADD rec.
    quality    : {ticker: {"score": float|None, "signal": str|None, "rr": float|None}}
                 supplied by app.py from the cached load_all bundles (orchestration
                 layer owns the data fetch; this function stays pure/testable).
    buy_gate   : composite threshold a candidate must clear to be a genuine Buy.

    Returns a list of dicts {ticker, score, signal, rr, passes}, where:
      passes is True  -> scored at/above the Buy gate (a real, actionable entry)
      passes is False -> scored but below the Buy gate (diversifies, but weak entry)
      passes is None  -> no score available (couldn't load) — surfaced, not hidden

    Sorted best-first: gate-passers by composite desc, then scored-but-failing by
    composite desc, then unscored. Callers should render passers prominently and
    keep the rest visible-but-demoted (never silently filter).
    """
    out: list[dict] = []
    for t in candidates:
        q = quality.get(t) or {}
        score = q.get("score")
        passes = (score >= buy_gate) if isinstance(score, (int, float)) else None
        out.append({
            "ticker": t,
            "score":  score,
            "signal": q.get("signal"),
            "rr":     q.get("rr"),
            "passes": passes,
        })

    def _rank(c: dict) -> tuple:
        # passers (0) before scored-failers (1) before unscored (2); within a
        # tier, higher composite first.
        tier = 0 if c["passes"] is True else (1 if c["passes"] is False else 2)
        return (tier, -(c["score"] if isinstance(c["score"], (int, float)) else 0))

    out.sort(key=_rank)
    return out


# ── Concentration-gate basis (extracted 2026-08-28, F-260 Phase 0) ───────────
# These two were inline in app.py's Home branch only (~4575-4579). The
# post-trade republisher (_refresh_portfolio_cache_after_trade) rebuilt
# port_df WITHOUT them, so after any logged trade:
#   * "Gate Weight (%)" silently vanished from _port_df_enriched, and all six
#     consumers fell through their `"Gate Weight (%)" if in columns else
#     "Weight (%)"` fallbacks — inert only while the 2026-07-09 equity-basis
#     reversal keeps the two columns identical, and a live defect the moment
#     margin option (c) is ever taken; and
#   * _acct_gate_cache kept describing the PRE-trade book.
# Extracting them means Home and the republisher cannot fork the gate's own
# denominator — a basis that depended on which page you last visited would be
# a genuine gate defect. There must be exactly TWO call sites, both calling
# these; do not reintroduce an inline copy.

def gate_basis(port_df: pd.DataFrame) -> dict:
    """The concentration gate's denominator and basis.

    EQUITY basis (2026-07-09 POLICY, reversing the 2026-06-26 net-capital
    "tighter-of-both"): the 15%/35% ceilings and the risk-advisor trim/nudge
    recommendations gate on plain equity weight (MV / invested equity). A
    TRANSIENT margin balance must not lurch a hard gate; leverage risk is
    surfaced separately as awareness-only and never gates. See
    account-baseline.md and project_concentration_discipline.

    Returns the exact `_acct_gate_cache` shape: {denom, basis, over_levered}.
    An empty/malformed frame yields denom 0.0 — callers must not treat that as
    a real book (a 0 denominator is "no measurable equity", never "no
    concentration"). Home reaches its own call only after an empty-frame
    st.stop(), so 0.0 is the republisher's case, not Home's.
    """
    denom = 0.0
    if port_df is not None and not port_df.empty and "Market Value" in port_df.columns:
        denom = _safe_float(port_df["Market Value"].sum(), 0.0)
    return {"denom": denom, "basis": "equity", "over_levered": False}


def attach_gate_weight(port_df: pd.DataFrame) -> pd.DataFrame:
    """Add the "Gate Weight (%)" column, mutating and returning `port_df`.

    Gate Weight (%) == Weight (%) under the equity basis above. It is kept as
    a distinct column so the downstream `_gate_wt`/`_gate_wt_col` consumers
    read a name that means "the weight the gate judges", independent of any
    later basis change. Empty or column-less frames are returned untouched —
    an absent column is the documented fallback for every consumer, whereas a
    fabricated one would not be.
    """
    if port_df is not None and not port_df.empty and "Weight (%)" in port_df.columns:
        port_df["Gate Weight (%)"] = port_df["Weight (%)"]
    return port_df


def refresh_outcome(holdings: list, port_df: pd.DataFrame) -> str:
    """Classify a post-trade cache rebuild: "liquidated" | "outage" | "ok".

    Extracted so the branch is testable — it used to be `if not port_df.empty:`
    inside app.py, which has no unit coverage, and that single test collapsed
    two states meaning OPPOSITE things:

      holdings empty            -> the book genuinely is $0   (checked, nothing)
      holdings non-empty, but
      port_df came back empty   -> every bundle failed        (cannot determine)

    Both previously left `_portfolio_value` at its pre-trade figure, so selling
    the last position left a POSITIVE, fabricated book size behind — which
    F-261's refusal does not catch, because that fires on `<= 0` and this value
    is positive and wrong. "liquidated" must publish 0.0; "outage" must publish
    nothing at all and raise the staleness flag instead.
    """
    if not holdings:
        return "liquidated"
    if port_df is None or port_df.empty:
        return "outage"
    return "ok"
