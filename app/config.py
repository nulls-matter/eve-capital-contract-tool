from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

JANICE_API_KEY: str = os.getenv("JANICE_API_KEY", "").strip()
JANICE_CACHE_TTL_DAYS: int = int(os.getenv("JANICE_CACHE_TTL_DAYS", "3"))
DATA_DIR: Path = Path(os.getenv("DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

SDE_DIR: Path = DATA_DIR / "sde"
SDE_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH: Path = DATA_DIR / "app.db"
EVEREF_ARCHIVE_PATH: Path = DATA_DIR / "public-contracts-latest.v2.tar.bz2"
EVEREF_STRUCTURES_PATH: Path = DATA_DIR / "structures-latest.v2.json"
EVEREF_SOV_PATH: Path = DATA_DIR / "sovereignty-map-latest.json"
DOTLAN_FAVICON_PATH: Path = DATA_DIR / "dotlan-favicon.ico"
JANICE_FAVICON_PATH: Path = DATA_DIR / "janice-favicon.png"
CHANGELOG_PATH: Path = BASE_DIR / "CHANGELOG.md"
ICONS_DIR: Path = DATA_DIR / "icons"
ICONS_DIR.mkdir(parents=True, exist_ok=True)

# External URLs
FUZZWORK_CSV_BASE = "https://www.fuzzwork.co.uk/dump/latest/csv"
EVEREF_CONTRACTS_URL = "https://data.everef.net/public-contracts/public-contracts-latest.v2.tar.bz2"
EVEREF_INCURSIONS_URL = "https://data.everef.net/incursions/incursions-latest.json"
EVEREF_STRUCTURES_URL = "https://data.everef.net/structures/structures-latest.v2.json"
EVEREF_SOV_URL = "https://data.everef.net/sovereignty-map/sovereignty-map-latest.json"
JANICE_BASE_URL = "https://janice.e-351.com/api/rest/v2"
JANICE_APPRAISAL_BASE = "https://janice.e-351.com/a"
JANICE_FAVICON_URL = "https://janice.e-351.com/favicon-32x32.png"
DOTLAN_JUMP_BASE = "https://evemaps.dotlan.net/jump"
DOTLAN_SYSTEM_BASE = "https://evemaps.dotlan.net/system"
DOTLAN_FAVICON_URL = "https://evemaps.dotlan.net/favicon.ico"
EVE_IMAGE_ICON_URL = "https://images.evetech.net/types/{type_id}/icon?size=32"

# EVE Online exact constants
LY_METERS: float = 9_460_000_000_000_000.0
JITA_MARKET_ID: int = 2

# Regions / systems excluded from k-space cyno routing
# Jove Empire (10000004, 10000017, 10000019), Pochven (10000070), Zarzakh (30100000)
EXCLUDED_REGIONS: set[int] = {10000004, 10000017, 10000019, 10000070}
EXCLUDED_SYSTEMS: set[int] = {30100000}

# SDE Group / Category / Dogma Attribute IDs (sub-super capitals)
DREAD_GROUP_ID: int = 485
LANCER_GROUP_ID: int = 4594
CARRIER_GROUP_ID: int = 547
FAX_GROUP_ID: int = 1538
JF_GROUP_ID: int = 902
CAPITAL_GROUP_IDS: set[int] = {
    DREAD_GROUP_ID,
    LANCER_GROUP_ID,
    CARRIER_GROUP_ID,
    FAX_GROUP_ID,
    JF_GROUP_ID,
}
SHIP_CLASS_ORDER: dict[str, int] = {
    "Dread": 1,
    "Carrier": 2,
    "FAX": 3,
    "JF": 4,
}
MODULE_CATEGORY_ID: int = 7
ATTR_JUMP_FUEL_TYPE: int = 866
ATTR_JUMP_RANGE: int = 867
ATTR_JUMP_FUEL_AMOUNT: int = 868

# Fallback isotope type IDs (Oxygen, Nitrogen, Helium, Hydrogen)
ISOTOPE_TYPE_IDS: set[int] = {17887, 17888, 16274, 17889}

# Travel module checks (Cloaks & Warp Core Stabilizers)
# Prototype Cloaking Device I (11370), Improved Cloaking Device II (11577),
# Prototype 'Poncho' Cloaking Device I (20561), Improved 'Guise' Cloaking Device II (20565)
CLOAK_TYPE_IDS: set[int] = {11370, 11577, 20561, 20565}
WCS_GROUP_ID: int = 315

# Faction mapping from SDE raceID & canonical category ordering
RACE_TO_FACTION: dict[int, str] = {
    1: "Caldari",
    2: "Minmatar",
    4: "Amarr",
    8: "Gallente",
    135: "Triglavian",
}
CATEGORY_ORDER: dict[str, int] = {
    "T1": 1,
    "Navy": 2,
    "Lancer": 3,
    "Pirate": 4,
}

# HTTP User-Agent
USER_AGENT = "eve-capital-contract-tool/1.0"
