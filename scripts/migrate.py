"""Migrate content from WordPress (MySQL) to Directus (REST).

Phase-aware, resumable via state.json sub-checkpoints. Each phase rebuilds
in-memory maps from Directus (via wp_original_id) before doing work.

Usage:
  PYTHONUNBUFFERED=1 python scripts/migrate.py \
      --state-file state/.state.json \
      --mapping-file state/mappings.json \
      --discovery-file state/discovery.json \
      [--wp-docker-service wordpress_db]
"""

import argparse
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from lib.state import StateStore
from lib.directus_api import DirectusClient
from lib.wp_mysql import MySQLClient
from lib.mapping import MappingStore
from lib.collections import _pluralize

os.environ["PYTHONIOENCODING"] = "utf-8"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def _rebuild_map(dc: DirectusClient, ms: MappingStore, collection: str) -> None:
    for item in dc.list_all(collection):
        if item.get("wp_original_id"):
            ms.put(collection, int(item["wp_original_id"]), item["id"])


def migrate_authors(dc, mc, ms, state):
    if state.load()["migrate_subphase"]["authors_done"]:
        print("=== Authors: skip (done) ==="); return
    print("=== Authors ===")
    _rebuild_map(dc, ms, "authors")
    rows = mc.query("SELECT ID, user_login, user_email, display_name FROM wp_users;")
    for row in rows:
        wp_id = int(row[0])
        if ms.get("authors", wp_id):
            continue
        d = dc.post("/items/authors", {
            "name": row[3], "email": row[2], "slug": row[1],
            "wp_original_id": wp_id,
        })
        if d:
            ms.put("authors", wp_id, d["id"])
            print(f"  + {row[3]} (WP:{wp_id} -> D:{d['id']})")
    st = state.load()
    st["migrate_subphase"]["authors_done"] = True
    state.save(st)


def migrate_taxonomy(dc, mc, ms, state, taxonomy, collection, subphase_key):
    if state.load()["migrate_subphase"].get(subphase_key):
        print(f"=== {collection}: skip (done) ==="); return
    print(f"=== {collection} ===")
    _rebuild_map(dc, ms, collection)
    sql = f"""SELECT t.term_id, t.name, t.slug, IFNULL(tt.description,'')
    FROM wp_terms t JOIN wp_term_taxonomy tt ON t.term_id = tt.term_id
    WHERE tt.taxonomy = '{taxonomy}';"""
    rows = mc.query(sql)
    for row in rows:
        wp_id = int(row[0])
        if ms.get(collection, wp_id):
            continue
        data = {"name": row[1], "slug": row[2], "wp_original_id": wp_id}
        if len(row) > 3 and row[3]:
            data["description"] = row[3]
        d = dc.post(f"/items/{collection}", data)
        if d:
            ms.put(collection, wp_id, d["id"])
            print(f"  + {row[1]} (WP:{wp_id} -> D:{d['id']})")
    st = state.load()
    st["migrate_subphase"][subphase_key] = True
    state.save(st)


def build_parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-file", required=True)
    ap.add_argument("--mapping-file", required=True)
    ap.add_argument("--discovery-file", required=True)
    ap.add_argument("--wp-docker-service", default=None)
    return ap


def _clients(args):
    mc = MySQLClient(
        host=os.environ.get("WP_DB_HOST", "localhost"),
        port=int(os.environ.get("WP_DB_PORT", "3306")),
        user=os.environ["WP_DB_USER"],
        password=os.environ["WP_DB_PASSWORD"],
        database=os.environ["WP_DB_NAME"],
        docker_service=args.wp_docker_service,
    )
    dc = DirectusClient(os.environ["DIRECTUS_URL"], os.environ["DIRECTUS_ADMIN_TOKEN"])
    return mc, dc


def main():
    args = build_parser().parse_args()
    state = StateStore(Path(args.state_file))
    ms = MappingStore(Path(args.mapping_file))
    mc, dc = _clients(args)

    migrate_authors(dc, mc, ms, state)
    migrate_taxonomy(dc, mc, ms, state, "category", "categories", "categories_done")
    migrate_taxonomy(dc, mc, ms, state, "post_tag", "tags", "tags_done")

    # remaining phases added in next tasks

    # mark done only when all subphases done (updated in later tasks)
    print("Task 9 subset complete — see later tasks for media/posts/pages.")


if __name__ == "__main__":
    main()
