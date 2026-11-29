# Standalone Granada app review

Reviewed main at d2eefbc595669aa42df4e258276d0d5c13877b54 on 2026-11-28. Ran the documented unittest discovery on an isolated checkout with lab inference disabled for the fixture suite. All 83 tests passed. Started the actual dashboard in a separate process on loopback and fetched its HTML page and authenticated snapshot. Both returned HTTP 200. The snapshot discovered nine local campaigns. This smoke check covered the HTTP application and its data, not visual rendering or interaction in a browser.

One monitoring limitation remains. The dashboard adds every queued item with state pending to the same metric. The active coordinator can hold pending items outside its selected campaigns, so the displayed total can include tasks that are ineligible to run. The independent engine remains separate from the master claims ledger.

The coordinator PC has a per-user Windows scheduled task named Granada - revision local de la app. It checks main every five minutes and runs the suite locally on each new fetched SHA using a temporary checkout. Test output stays under the current user's LocalAppData/GranadaEngine/standalone-review directory. latest.json identifies the exact tested SHA and result. A completed revision is skipped on subsequent polls. Changes are kept on the review branch.
