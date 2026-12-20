"""Publish available units and rents from Rent Manager for the property websites.

Signs in to Rent Manager with the read-only WebsiteAPI user (RM_USERNAME / RM_PASSWORD
from GitHub secrets, never printed), reads properties and units, and writes one public
JSON file per property under data/. The websites load these files.

Only unit-level marketing facts are written: unit number, bedrooms, bathrooms, square
feet, rent and the date it is available. No tenant, lease or account data is read or
written.

Until the field mapping below is confirmed against Kapstone's Rent Manager, each file
is written with status "pending", which the websites treat as "no live listings yet".
Every run also writes data/fields.json: the names of the fields Rent Manager returns
(names only, no values), so the mapping can be checked.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

import requests

BASE = "https://kapstone.api.rentmanager.com"
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
CONFIG = json.loads((ROOT / "config.json").read_text())


def sign_in() -> str:
    user, pw = os.environ.get("RM_USERNAME"), os.environ.get("RM_PASSWORD")
    if not user or not pw:
        sys.exit("RM_USERNAME / RM_PASSWORD are not set.")
    r = requests.post(f"{BASE}/Authentication/AuthorizeUser",
                      json={"Username": user, "Password": pw}, timeout=30)
    if r.status_code != 200:
        sys.exit(f"Rent Manager sign-in failed: HTTP {r.status_code}")
    return r.json() if r.text.startswith('"') else r.text.strip()


def sign_out(s: requests.Session) -> None:
    tok = s.headers.get("X-RM12Api-ApiToken")
    if tok:
        s.post(f"{BASE}/Authentication/DeAuthorize", params={"token": tok}, timeout=30)


def get_all(s: requests.Session, path: str, **params) -> list[dict]:
    rows, page = [], 1
    while True:
        r = s.get(f"{BASE}/{path}", params=dict(params, pageSize=500, pageNumber=page), timeout=120)
        if r.status_code == 204:
            return rows
        r.raise_for_status()
        batch = r.json()
        rows += batch
        if len(batch) < 500:
            return rows
        page += 1


def try_get(s: requests.Session, path: str, **params):
    """Return (rows, error) without raising, for optional reads."""
    try:
        return get_all(s, path, **params), None
    except requests.HTTPError as e:
        return None, f"HTTP {e.response.status_code}"
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__


def field_names(rows) -> dict:
    """Field names and value types only, never values."""
    out: dict = {}
    for row in rows or []:
        for k, v in row.items():
            if isinstance(v, dict):
                out.setdefault(k, {}).update({kk: type(vv).__name__ for kk, vv in v.items()})
            elif isinstance(v, list):
                inner = out.setdefault(k, {"_list": True})
                for item in v[:3]:
                    if isinstance(item, dict):
                        inner.update({kk: type(vv).__name__ for kk, vv in item.items()})
            else:
                out.setdefault(k, type(v).__name__)
    return out


PROBE_EMBEDS = ["MarketRents", "CurrentMarketRent", "UnitStatuses", "CurrentUnitStatus",
                "CurrentOccupancyStatus", "IsVacant", "Leases", "CurrentLease", "Images",
                "UnitImages", "Amenities", "Addresses", "UnitType.MarketRents"]
PROBE_RESOURCES = ["MarketRents", "UnitStatuses", "UnitStatusTypes", "UnitTypes", "Vacancies"]


def probe(s: requests.Session) -> dict:
    """Which optional unit data this login can read: HTTP result and field names only."""
    out = {"embeds": {}, "resources": {}}
    for e in PROBE_EMBEDS:
        r = s.get(f"{BASE}/Units", params={"embeds": e, "pageSize": 20, "pageNumber": 1}, timeout=60)
        entry = {"http": r.status_code}
        if r.status_code == 200 and r.text.strip():
            names = field_names(r.json())
            key = e.split(".")[0]
            entry["fields"] = names.get(key) if key in names else sorted(names)
        out["embeds"][e] = entry
    for res in PROBE_RESOURCES:
        r = s.get(f"{BASE}/{res}", params={"pageSize": 20, "pageNumber": 1}, timeout=60)
        entry = {"http": r.status_code}
        if r.status_code == 200 and r.text.strip():
            entry["fields"] = field_names(r.json())
        out["resources"][res] = entry
    return out


def first(d: dict, *keys):
    for k in keys:
        cur = d
        for part in k.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur not in (None, ""):
            return cur
    return None


def plan_label(beds, baths) -> str | None:
    """Public floor plan name from bedrooms and bathrooms, not Rent Manager's internal code."""
    if beds is None:
        return None
    b = f"{int(baths) if float(baths).is_integer() else baths}" if baths is not None else None
    return f"{beds} Bed" + (f" / {b} Bath" if b else "")


def to_unit(u: dict, mapping: dict) -> dict | None:
    """Turn a Rent Manager unit into the website's unit format, or None if not available."""
    vac = first(u, *mapping["vacant"])
    if vac is not True:
        return None
    if str(first(u, "UnitType.Name") or "") in CONFIG.get("exclude_unit_types", []):
        return None
    avail = first(u, *mapping["available_date"])
    return {
        "unit": u.get("Name"),
        "beds": first(u, *mapping["beds"]),
        "baths": first(u, *mapping["baths"]),
        "sqft": first(u, *mapping["sqft"]),
        "rent": first(u, *mapping["rent"]),
        "floorplan": plan_label(first(u, *mapping["beds"]), first(u, *mapping["baths"])),
        "availableDate": (str(avail)[:10] if avail else None),
        "marketable": True,
        "status": "available",
    }


def main() -> None:
    DATA.mkdir(exist_ok=True)
    s = requests.Session()
    s.headers["X-RM12Api-ApiToken"] = sign_in()
    try:
        props = get_all(s, "Properties", fields="PropertyID,Name,ShortName")
        units, err = try_get(s, "Units", embeds=",".join(CONFIG["unit_embeds"]))
        if units is None:
            print(f"Units with embeds not readable ({err}); reading plain units.")
            units = get_all(s, "Units")
        probes = probe(s) if CONFIG.get("probe") else None
    finally:
        sign_out(s)

    (DATA / "fields.json").write_text(json.dumps({
        "checkedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "unitCount": len(units),
        "unitFields": field_names(units),
        "propertyNames": sorted(p.get("Name", "") for p in props),
        "probes": probes,
    }, indent=1, sort_keys=True))

    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    by_name = {p.get("Name"): p.get("PropertyID") for p in props}
    summary: dict = {}
    for slug, site in CONFIG["properties"].items():
        pid = by_name.get(site["rm_name"])
        rows = [u for u in units if u.get("PropertyID") == pid]
        live = CONFIG.get("mapping_confirmed") is True and pid is not None
        listed = []
        if live:
            per_type: dict = {}
            cap = CONFIG.get("max_per_unit_type")
            for u in sorted(rows, key=lambda r: str(r.get("Name"))):
                x = to_unit(u, CONFIG["mapping"])
                if not x:
                    continue
                t = str(first(u, "UnitType.Name") or "")
                types = site.get("unit_types") or {}
                if cap and per_type.get(t, 0) >= cap:
                    continue
                per_type[t] = per_type.get(t, 0) + 1
                if t in types:
                    x["floorplan"] = types[t]
                    x["group"] = list(types).index(t)
                else:
                    # A unit type not named in config.json still shows, labeled from its size.
                    x["floorplan"] = f"{x['beds']} Bedroom" + (" Renovated" if t.endswith(" RH") else "")
                    x["group"] = len(types)
                listed.append(x)
        out = {
            "status": "live" if live else "pending",
            "property": slug,
            "updatedAt": now,
            "applicationUrl": site["application_url"],
            "units": sorted(listed, key=lambda x: (x.get("group", 0), str(x["unit"]))),
        }
        (DATA / f"{slug}.json").write_text(json.dumps(out, indent=1))
        summary[slug] = {
            "unitsInRentManager": len(rows),
            "vacant": sum(1 for u in rows if u.get("IsVacant") is True),
            "listed": len(listed),
            "listedWithRent": sum(1 for x in listed if x["rent"]),
            "unitsWithPhotos": sum(1 for u in rows if u.get("Images")),
            "floorPlans": sorted({str(first(u, "UnitType.Name") or "") for u in rows} - {""}),
        }
        print(f"{slug}: {'live' if live else 'pending'}, {len(rows)} units in Rent Manager, {len(listed)} listed")
    (DATA / "summary.json").write_text(json.dumps({"updatedAt": now, "properties": summary}, indent=1))


if __name__ == "__main__":
    main()
