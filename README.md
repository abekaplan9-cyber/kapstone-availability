# Kapstone availability

Publishes available units and rents from Rent Manager for the Avalon Apartments and
Petersburg Square websites.

- Every 3 hours, `.github/workflows/sync.yml` runs `sync_availability.py`.
- The script signs in as the read-only Rent Manager user `WebsiteAPI`. Its password is the
  encrypted repository secret `RM_PASSWORD` and is never stored in this repository.
- It writes `data/avalon.json` and `data/petersburg.json`, which the websites load.
  Only marketing facts are written: unit, bedrooms, bathrooms, square feet, rent and
  available date. No tenant or lease data.
- `data/fields.json` lists the field names Rent Manager returns (names only), used to
  confirm the mapping in `config.json`. Until `mapping_confirmed` is `true`, the files
  say `"status": "pending"` and the websites show no live listings.
- Run it now: Actions > Sync availability > Run workflow.
- At most `max_per_unit_type` (5) vacant units of each Rent Manager unit type are listed per property; as units lease, the next vacant ones fill in on the next run.
- Every vacant unit type is listed (up to the cap). `unit_types` in `config.json` sets each type's display name and order; RH plans are the renovated ones. The corporate unit type is left out.
