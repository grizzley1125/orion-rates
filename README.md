# orion-rates

IRS business standard mileage rates for the Orion app.

Orion fetches `rates.json` from
https://raw.githubusercontent.com/grizzley1125/orion-rates/main/rates.json
about every 30 days (weekly while a trip has no rate, and soon after each app update).
The request carries no user, trip or device data.

## File format (schemaVersion 1)

- `effectiveFrom`: ISO date `YYYY-MM-DD`, 2022-01-01 or later, at most one year ahead.
- `millsPerMile`: tenths of a cent per mile, whole number 400-1500 (72.5¢ = 725).
- `citation`: IRS news release number, letters/digits/space/dot/hyphen, max 40 characters (e.g. `IR-2026-29`).
- No duplicate dates, at most 200 rows. Extra keys are ignored.
- A breaking format change needs a new `schemaVersion`; older apps then report "Rate file invalid" and change nothing.

## Publish checklist

1. Verify the new rate on https://www.irs.gov/tax-professionals/standard-mileage-rates and note the IR news release number.
2. Edit `rates.json`: keep the FULL list since 2022 and add the new row with its citation.
   Never delete a year: the app rejects a file that is missing any year it has seen before.
3. To correct a value, change it in place. The app asks the user to confirm before any existing trip value changes, and a rate the user entered always wins.
4. Validate locally: copy `rates.json` to Orion's `app/src/test/resources/rates.json` and run
   `scripts/gw.sh :app:testDebugUnitTest --tests "*PublishedRateFileTest"`.
5. Commit to `main`. Wait 5 minutes (GitHub's raw CDN caches for up to 300 s).
6. In Orion: Settings > IRS mileage rates > Check for updates. Expect "New rate added" or "Update available — review".

## Automatic checks

`.github/workflows/check-irs.yml` runs on the 1st of every month and daily Dec 15-31
(also manually via Actions > Check IRS mileage rates > Run workflow). It reads the rates table on
https://www.irs.gov/tax-professionals/standard-mileage-rates, and if a 2022+ rate or date differs
from `rates.json` it opens a pull request with the full validated file (no year ever removed).

- It never commits to `main`: review the PR against the IRS page and IR news release, then merge.
- If the IRS page layout changes, the run fails instead of guessing; GitHub emails you. Then update
  `rates.json` by hand with the checklist above.
- Local test: `python3 -m unittest discover -s tests`.

## Security

Keep two-factor authentication on this GitHub account. Anyone who can push here can offer rates to the app
(the app limits them to 40-150¢, requires confirmation for any change to existing trip values, and never overrides a user-entered rate).
