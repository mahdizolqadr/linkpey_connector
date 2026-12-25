# LinkPey for Odoo

Odoo module `linkpey_connector`: every product, blog post, event, … published on the Odoo
website is sent to Telegram, Eitaa, Bale, Rubika, Soroush, iGap and Shad channels through
the [LinkPey](https://linkpey.com) public API, as soon as it is published.

| Branch | Odoo |
|--------|------|
| `19.0` | 19.0 |

## Setup

**On linkpey.com (once)**

1. Create an account on [linkpey.com](https://linkpey.com) (any active plan, the free plan included).
2. Connect your messenger accounts — Telegram, Eitaa, Bale, Rubika, Soroush, iGap, Shad — with the
   account that is an admin of your channels (bot-token logins cannot be used for the API).
3. Panel → **Developer**: switch on API for those accounts and for your channels, then create the
   **API token** and copy it (it is shown in full only once).

**In Odoo**

1. Install the module (it needs the Website app).
2. Settings → LinkPey: paste the API token and press *Save*; your channels are listed.
3. Same page: switch on blog posts / products / events, tick the channels, adjust the message, *Save*.
4. Publish: the record is in your channels a few seconds later. LinkPey → Send log shows every send.

Other content types and filters: LinkPey → Advanced → Publishing rules.

## How it works

- `models/published_mixin.py` extends `website.published.mixin`, so every publishable model
  reports when a record goes from unpublished to published (create or write).
- Matching rules create one `linkpey.job` per record and channel. The jobs are sent right after
  the transaction is committed (`cr.postcommit`), when the record, its images and prices are
  saved. A cron (every 5 minutes) is only the fallback: network errors (3 tries) and bulk
  publishing (more than 5 records at once).
- A record is sent automatically once per rule. Module install, demo data and file imports
  are never sent.

## Tests

```bash
docker compose up -d db
docker compose run --rm odoo odoo -d linkpey_test -i linkpey_connector \
    --test-enable --test-tags /linkpey_connector --stop-after-init
docker compose up -d                                # then open http://localhost:8069 (admin / admin)
python3 linkpey_connector/tests/test_template.py    # template tests, no Odoo needed
```
