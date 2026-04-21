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

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from lib.state import StateStore
from lib.directus_api import DirectusClient
from lib.wp_mysql import MySQLClient
from lib.mapping import MappingStore
from lib.collections import _pluralize

IMAGE_MAGIC = (
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"\xff\xd8\xff",  # JPEG
    b"GIF87a",
    b"GIF89a",
    b"RIFF",  # WebP (further checks below)
    b"<svg",
    b"<?xml",  # SVG with XML prolog
    b"BM",  # BMP
    b"II*\x00",  # TIFF LE
    b"MM\x00*",  # TIFF BE
)


def _looks_like_image(head: bytes, content_type: str, wp_mime: str) -> bool:
    """Guess whether downloaded bytes are a real image.

    Rejects WordPress install.php HTML that gets served when a stale
    docker-proxy mapping routes requests to the wrong container.
    """
    if head.startswith(b"<!DOCTYPE") or b"<html" in head[:200].lower():
        return False
    if content_type.startswith("image/") or content_type == "image/svg+xml":
        return True
    if wp_mime and wp_mime.startswith("image/"):
        return True
    for magic in IMAGE_MAGIC:
        if head.startswith(magic):
            return True
    return False


def _validate_media_url(url: str, wp_mime: str, timeout: int = 10) -> tuple[bool, str]:
    """HEAD + small GET range to check that `url` returns a real image.

    Returns (ok, reason). On failure, reason is a short human-readable string
    suitable for state.append_error.
    """
    try:
        head = requests.head(url, allow_redirects=True, timeout=timeout)
    except requests.RequestException as e:
        return False, f"HEAD failed: {e}"
    if head.status_code != 200:
        return False, f"HEAD status {head.status_code}"
    ct = (head.headers.get("Content-Type") or "").lower()
    if "html" in ct:
        return False, f"HEAD returned Content-Type={ct!r} (likely install.php)"
    cl = head.headers.get("Content-Length")
    if cl and cl.isdigit() and int(cl) < 256:
        return False, f"Content-Length={cl} too small for an image"
    try:
        sniff = requests.get(
            url,
            stream=True,
            timeout=timeout,
            headers={"Range": "bytes=0-255"},
        )
        body = sniff.raw.read(256) if sniff.status_code in (200, 206) else b""
        sniff.close()
    except requests.RequestException as e:
        return False, f"GET range failed: {e}"
    if not _looks_like_image(body, ct, wp_mime or ""):
        return False, f"body does not look like an image (head={body[:16]!r}, ct={ct!r})"
    return True, "ok"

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


def migrate_media(dc, mc, state):
    st = state.load()
    print("=== Media ===")
    wp_host = os.environ.get("WP_SITE_URL", "")
    wp_internal = os.environ.get("WP_INTERNAL_URL", "")

    # rebuild file title -> uuid
    files = dc.get("/files?fields=id,title&limit=-1") or []
    titles = {f["title"]: f["id"] for f in files if f.get("title")}

    rows = mc.query(
        "SELECT ID, post_title, guid, post_mime_type FROM wp_posts "
        "WHERE post_type='attachment' ORDER BY ID;"
    )
    done_count = st["migrate_subphase"]["media_done_count"]
    new_count = 0
    skipped = 0
    for i, row in enumerate(rows):
        wp_id = int(row[0])
        title = row[1]
        if title in titles:
            continue
        if i < done_count:
            continue
        url = row[2]
        wp_mime = row[3] if len(row) > 3 else ""
        if wp_host and wp_internal:
            url = url.replace(wp_host, wp_internal)

        # Pre-flight: reject URLs that would store install.php HTML as an image.
        ok, reason = _validate_media_url(url, wp_mime)
        if not ok:
            skipped += 1
            state.append_error(
                phase="migrate",
                subphase="media.validation_failed",
                wp_id=wp_id,
                error=f"skip {title}: {reason[:180]}",
                retries=0,
            )
            print(f"  ! SKIP {title} (WP:{wp_id}) — {reason[:120]}")
            st2 = state.load()
            st2["migrate_subphase"]["media_done_count"] = i + 1
            state.save(st2)
            continue

        try:
            d = dc.post("/files/import", {"url": url, "data": {"title": title}})
            if d:
                titles[title] = d["id"]
                new_count += 1
                print(f"  + {title} (WP:{wp_id} -> D:{d['id']})")
        except RuntimeError as e:
            state.append_error(phase="migrate", subphase="media",
                               wp_id=wp_id, error=str(e)[:200], retries=3)
            print(f"  X {title} (WP:{wp_id}) FAILED: {str(e)[:80]}")
        st2 = state.load()
        st2["migrate_subphase"]["media_done_count"] = i + 1
        state.save(st2)
    print(f"  = {new_count} imported, {skipped} skipped (bad content), {len(titles)} total")


def _meta_value(mc, post_id, key):
    rows = mc.query(
        f"SELECT meta_value FROM wp_postmeta WHERE post_id={post_id} "
        f"AND meta_key='{key}' LIMIT 1;"
    )
    return rows[0][0] if rows else None


def migrate_posts(dc, mc, ms, state):
    print("=== Posts ===")
    _rebuild_map(dc, ms, "posts")
    _rebuild_map(dc, ms, "authors")

    files = dc.get("/files?fields=id,title&limit=-1") or []
    titles = {f["title"]: f["id"] for f in files if f.get("title")}

    rows = mc.query(
        "SELECT ID, post_author, post_date, post_title, post_name, "
        "post_status, post_modified FROM wp_posts "
        "WHERE post_type='post' AND post_status IN ('publish','draft') "
        "ORDER BY ID;"
    )

    st = state.load()
    done = st["migrate_subphase"]["posts_done_count"]

    for i, row in enumerate(rows):
        wp_id = int(row[0])
        if ms.get("posts", wp_id):
            continue
        if i < done:
            continue

        content = mc.query_json(
            f"SELECT JSON_OBJECT('c', post_content, 'e', post_excerpt) "
            f"FROM wp_posts WHERE ID={wp_id};"
        )
        status = "published" if row[5] == "publish" else "draft"
        author_id = ms.get("authors", int(row[1]))

        thumb = _meta_value(mc, wp_id, "_thumbnail_id")
        featured = None
        if thumb:
            t_rows = mc.query(
                f"SELECT post_title FROM wp_posts WHERE ID={int(thumb)};"
            )
            if t_rows and t_rows[0][0] in titles:
                featured = titles[t_rows[0][0]]

        data = {
            "title": row[3], "slug": row[4],
            "content": content.get("c", "") or "",
            "excerpt": content.get("e") or None,
            "status": status,
            "published_date": row[2],
            "modified_date": row[6],
            "author": author_id,
            "wp_original_id": wp_id,
        }
        if featured:
            data["featured_image"] = featured

        extra = {}
        for key in ("source_url", "reading_time", "difficulty_level", "is_featured"):
            v = _meta_value(mc, wp_id, key)
            if v is not None:
                extra[key] = v
        if extra:
            data["extra_meta"] = extra

        try:
            d = dc.post("/items/posts", data)
            if d:
                ms.put("posts", wp_id, d["id"])
                print(f"  + {row[3]} (WP:{wp_id} -> D:{d['id']}) [{status}]")
        except RuntimeError as e:
            state.append_error(phase="migrate", subphase="posts",
                               wp_id=wp_id, error=str(e)[:200], retries=3)
            print(f"  X {row[3]} (WP:{wp_id}) FAILED: {str(e)[:80]}")

        st2 = state.load()
        st2["migrate_subphase"]["posts_done_count"] = i + 1
        state.save(st2)


def migrate_pages(dc, mc, ms, state):
    print("=== Pages ===")
    _rebuild_map(dc, ms, "pages")
    _rebuild_map(dc, ms, "authors")

    rows = mc.query(
        "SELECT ID, post_author, post_date, post_title, post_name, "
        "post_status, menu_order, post_parent FROM wp_posts "
        "WHERE post_type='page' AND post_status IN ('publish','draft') "
        "ORDER BY ID;"
    )

    parents = {}
    st = state.load()
    done = st["migrate_subphase"]["pages_done_count"]

    for i, row in enumerate(rows):
        wp_id = int(row[0])
        parents[wp_id] = int(row[7]) if row[7] else 0
        if ms.get("pages", wp_id):
            continue
        if i < done:
            continue
        content = mc.query_json(
            f"SELECT JSON_OBJECT('c', post_content) FROM wp_posts WHERE ID={wp_id};"
        )
        status = "published" if row[5] == "publish" else "draft"
        data = {
            "title": row[3], "slug": row[4],
            "content": content.get("c", "") or "",
            "status": status, "published_date": row[2],
            "author": ms.get("authors", int(row[1])),
            "menu_order": int(row[6]) if row[6] else 0,
            "wp_original_id": wp_id,
        }
        try:
            d = dc.post("/items/pages", data)
            if d:
                ms.put("pages", wp_id, d["id"])
                print(f"  + {row[3]} (WP:{wp_id} -> D:{d['id']}) [{status}]")
        except RuntimeError as e:
            state.append_error(phase="migrate", subphase="pages",
                               wp_id=wp_id, error=str(e)[:200], retries=3)

        st2 = state.load()
        st2["migrate_subphase"]["pages_done_count"] = i + 1
        state.save(st2)

    # parent pass
    print("  -- parent references --")
    for wp_id, wp_parent in parents.items():
        if wp_parent > 0:
            d_page = ms.get("pages", wp_id)
            d_parent = ms.get("pages", wp_parent)
            if d_page and d_parent:
                try:
                    dc.patch(f"/items/pages/{d_page}", {"parent_page": d_parent})
                    print(f"  + Page D:{d_page} -> Parent D:{d_parent}")
                except RuntimeError as e:
                    state.append_error(phase="migrate", subphase="pages_parents",
                                       wp_id=wp_id, error=str(e)[:200], retries=3)


def migrate_site_settings(dc, state, discovery):
    """Populate the site_settings singleton from discovery.site_options.

    Idempotent: if a row with id=1 exists, PATCH; otherwise POST. Skip
    entirely on re-run when checkpoint already set (allows `--redownload-corrupt`
    and partial reruns not to thrash unchanged fields).
    """
    st = state.load()
    if st["migrate_subphase"].get("site_settings_done"):
        print("=== Site settings: skip (done) ==="); return
    print("=== Site settings ===")
    opts = discovery.get("site_options") or {}
    if not opts:
        print("  ~ no wp_options discovered, skipping")
        st2 = state.load()
        st2["migrate_subphase"]["site_settings_done"] = True
        state.save(st2)
        return

    data = {
        "blogname": opts.get("blogname", "") or "",
        "blogdescription": opts.get("blogdescription", "") or "",
        "siteurl": opts.get("siteurl", "") or "",
        "home_url": opts.get("home", "") or "",
    }

    existing = dc.get("/items/site_settings?limit=1") or []
    if existing:
        row_id = existing[0]["id"]
        try:
            dc.patch(f"/items/site_settings/{row_id}", data)
            print(f"  ~ updated site_settings id={row_id} ({data['blogname']!r})")
        except RuntimeError as e:
            state.append_error(phase="migrate", subphase="site_settings",
                               error=str(e)[:200], retries=0)
            print(f"  X PATCH failed: {str(e)[:80]}")
    else:
        try:
            d = dc.post("/items/site_settings", data)
            if d:
                print(f"  + created site_settings id={d['id']} ({data['blogname']!r})")
        except RuntimeError as e:
            state.append_error(phase="migrate", subphase="site_settings",
                               error=str(e)[:200], retries=0)
            print(f"  X POST failed: {str(e)[:80]}")

    st2 = state.load()
    st2["migrate_subphase"]["site_settings_done"] = True
    state.save(st2)


def migrate_nav_menus(dc, state, discovery):
    """Populate the navigation collection from discovery.nav_menus.

    One row per WP menu. Idempotent via wp_original_id. Items are stored
    as a JSON array so the downstream frontend can render the whole menu
    in a single read.
    """
    st = state.load()
    if st["migrate_subphase"].get("nav_menus_done"):
        print("=== Navigation menus: skip (done) ==="); return
    print("=== Navigation menus ===")
    menus = discovery.get("nav_menus") or []
    if not menus:
        print("  ~ no WP nav menus discovered, skipping")
        st2 = state.load()
        st2["migrate_subphase"]["nav_menus_done"] = True
        state.save(st2)
        return

    existing = dc.get("/items/navigation?fields=id,wp_original_id&limit=-1") or []
    by_wp_id = {int(r["wp_original_id"]): r["id"] for r in existing if r.get("wp_original_id")}

    for menu in menus:
        wp_id = int(menu["term_id"])
        name = menu.get("name") or f"menu-{wp_id}"
        slug = name.lower().replace(" ", "-")
        items_payload = [
            {
                "label": it.get("label") or "",
                "url": it.get("url") or "",
                "order": int(it.get("order") or 0),
                "parent": int(it.get("parent") or 0),
                "wp_id": int(it.get("wp_id") or 0),
            }
            for it in (menu.get("items") or [])
        ]
        data = {
            "name": name,
            "slug": slug,
            "items": items_payload,
            "wp_original_id": wp_id,
        }
        if wp_id in by_wp_id:
            row_id = by_wp_id[wp_id]
            try:
                dc.patch(f"/items/navigation/{row_id}", data)
                print(f"  ~ updated {name} (WP:{wp_id} -> D:{row_id}, {len(items_payload)} items)")
            except RuntimeError as e:
                state.append_error(phase="migrate", subphase="nav_menus",
                                   wp_id=wp_id, error=str(e)[:200], retries=0)
                print(f"  X PATCH {name} failed: {str(e)[:80]}")
        else:
            try:
                d = dc.post("/items/navigation", data)
                if d:
                    print(f"  + {name} (WP:{wp_id} -> D:{d['id']}, {len(items_payload)} items)")
            except RuntimeError as e:
                state.append_error(phase="migrate", subphase="nav_menus",
                                   wp_id=wp_id, error=str(e)[:200], retries=0)
                print(f"  X POST {name} failed: {str(e)[:80]}")

    st2 = state.load()
    st2["migrate_subphase"]["nav_menus_done"] = True
    state.save(st2)


def migrate_custom_post_types(dc, mc, ms, state, discovery):
    print("=== Custom post_types ===")
    st = state.load()
    done_list = set(st["migrate_subphase"]["custom_types_done"])
    for cpt in discovery.get("custom_post_types", []):
        post_type = cpt["post_type"]
        if post_type in done_list:
            continue
        collection = _pluralize(post_type)
        _rebuild_map(dc, ms, collection)
        rows = mc.query(
            "SELECT ID, post_author, post_date, post_title, post_name, post_status "
            f"FROM wp_posts WHERE post_type='{post_type}' "
            f"AND post_status IN ('publish','draft') ORDER BY ID;"
        )
        for row in rows:
            wp_id = int(row[0])
            if ms.get(collection, wp_id):
                continue
            content = mc.query_json(
                f"SELECT JSON_OBJECT('c', post_content) FROM wp_posts WHERE ID={wp_id};"
            )
            data = {
                "title": row[3], "slug": row[4],
                "content": content.get("c", "") or "",
                "status": "published" if row[5] == "publish" else "draft",
                "published_date": row[2],
                "author": ms.get("authors", int(row[1])),
                "wp_original_id": wp_id,
            }
            try:
                d = dc.post(f"/items/{collection}", data)
                if d:
                    ms.put(collection, wp_id, d["id"])
                    print(f"  + [{collection}] {row[3]} WP:{wp_id} -> D:{d['id']}")
            except RuntimeError as e:
                state.append_error(phase="migrate", subphase=f"custom:{post_type}",
                                   wp_id=wp_id, error=str(e)[:200], retries=3)
        done_list.add(post_type)
        st2 = state.load()
        st2["migrate_subphase"]["custom_types_done"] = sorted(done_list)
        state.save(st2)


def _junction_exists(dc, junction, parent_id, related_id, parent_field, related_field):
    q = (f"/items/{junction}"
         f"?filter[{parent_field}][_eq]={parent_id}"
         f"&filter[{related_field}][_eq]={related_id}&limit=1")
    got = dc.get(q) or []
    return len(got) > 0


def migrate_relationships(dc, mc, ms, state, discovery):
    if state.load()["migrate_subphase"]["relationships_done"]:
        print("=== Relationships: skip (done) ==="); return
    print("=== Post-Category ===")
    rows = mc.query(
        "SELECT tr.object_id, tt.term_id FROM wp_term_relationships tr "
        "JOIN wp_term_taxonomy tt ON tr.term_taxonomy_id = tt.term_taxonomy_id "
        "WHERE tt.taxonomy='category' AND tr.object_id IN "
        "(SELECT ID FROM wp_posts WHERE post_type='post' "
        "AND post_status IN ('publish','draft'));"
    )
    for r in rows:
        dp = ms.get("posts", int(r[0]))
        dc_ = ms.get("categories", int(r[1]))
        if dp and dc_ and not _junction_exists(dc, "posts_categories", dp, dc_,
                                               "posts_id", "categories_id"):
            dc.post("/items/posts_categories",
                    {"posts_id": dp, "categories_id": dc_})
            print(f"  + Post D:{dp} -> Cat D:{dc_}")

    print("=== Post-Tag ===")
    rows = mc.query(
        "SELECT tr.object_id, tt.term_id FROM wp_term_relationships tr "
        "JOIN wp_term_taxonomy tt ON tr.term_taxonomy_id = tt.term_taxonomy_id "
        "WHERE tt.taxonomy='post_tag' AND tr.object_id IN "
        "(SELECT ID FROM wp_posts WHERE post_type='post' "
        "AND post_status IN ('publish','draft'));"
    )
    for r in rows:
        dp = ms.get("posts", int(r[0]))
        dt = ms.get("tags", int(r[1]))
        if dp and dt and not _junction_exists(dc, "posts_tags", dp, dt,
                                              "posts_id", "tags_id"):
            dc.post("/items/posts_tags", {"posts_id": dp, "tags_id": dt})
            print(f"  + Post D:{dp} -> Tag D:{dt}")

    # custom taxonomies junctions
    for tax in discovery.get("custom_taxonomies", []):
        coll = _pluralize(tax)
        _rebuild_map(dc, ms, coll)
        junction = f"posts_{coll}"
        rows = mc.query(
            "SELECT tr.object_id, tt.term_id FROM wp_term_relationships tr "
            "JOIN wp_term_taxonomy tt ON tr.term_taxonomy_id = tt.term_taxonomy_id "
            f"WHERE tt.taxonomy='{tax}';"
        )
        for r in rows:
            dp = ms.get("posts", int(r[0]))
            dx = ms.get(coll, int(r[1]))
            if dp and dx and not _junction_exists(
                dc, junction, dp, dx, "posts_id", f"{coll}_id"
            ):
                dc.post(f"/items/{junction}",
                        {"posts_id": dp, f"{coll}_id": dx})
                print(f"  + Post D:{dp} -> {coll} D:{dx}")

    st = state.load()
    st["migrate_subphase"]["relationships_done"] = True
    st["checkpoints"]["migrate_done"] = True
    st["phase"] = "verify"
    state.save(st)
    print("  + relationships_done, phase=verify")


def build_parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-file", required=True)
    ap.add_argument("--mapping-file", required=True)
    ap.add_argument("--discovery-file", required=True)
    ap.add_argument("--wp-docker-service", default=None)
    ap.add_argument(
        "--redownload-corrupt",
        action="store_true",
        help="Scan Directus files, delete those whose content is HTML or tiny, "
        "reset media_done_count so a rerun re-imports them cleanly.",
    )
    return ap


def cleanup_corrupt_media(dc: DirectusClient, state) -> int:
    """Remove Directus files whose stored content is HTML or suspiciously small.

    Typical cause: wp-to-directus downloaded install.php HTML because a stale
    docker-proxy port mapping routed WP asset URLs to the wrong container.

    Returns number of files deleted.
    """
    print("=== Cleanup corrupt media ===")
    base = os.environ["DIRECTUS_URL"].rstrip("/")
    token = os.environ["DIRECTUS_ADMIN_TOKEN"]
    files = dc.get("/files?fields=id,title,type,filesize&limit=-1") or []
    deleted = 0
    for f in files:
        ftype = (f.get("type") or "").lower()
        fsize = int(f.get("filesize") or 0)
        suspicious = False
        reason = ""
        if "html" in ftype:
            suspicious = True
            reason = f"type={ftype}"
        elif 0 < fsize < 1024:
            # Fetch a few bytes to be sure.
            try:
                r = requests.get(
                    f"{base}/assets/{f['id']}?access_token={token}",
                    timeout=10,
                    stream=True,
                )
                head = r.raw.read(256) if r.status_code == 200 else b""
                r.close()
                if not _looks_like_image(head, ftype, ""):
                    suspicious = True
                    reason = f"tiny ({fsize}B) non-image"
            except requests.RequestException:
                pass
        if suspicious:
            try:
                dc._request("DELETE", f"/files/{f['id']}")
                deleted += 1
                print(f"  - deleted {f['title']} ({f['id']}) — {reason}")
            except RuntimeError as e:
                print(f"  X failed to delete {f['id']}: {e}")
    # Reset the media counter so the next migrate_media re-imports everything missing.
    st = state.load()
    st["migrate_subphase"]["media_done_count"] = 0
    state.save(st)
    print(f"  = removed {deleted} corrupt files; media_done_count reset to 0")
    return deleted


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

    if args.redownload_corrupt:
        cleanup_corrupt_media(dc, state)
        # Do not continue the rest of the pipeline; operator should re-invoke skill.
        print("Cleanup done. Re-invoca la skill per riscaricare i media puliti.")
        return

    migrate_authors(dc, mc, ms, state)
    migrate_taxonomy(dc, mc, ms, state, "category", "categories", "categories_done")
    migrate_taxonomy(dc, mc, ms, state, "post_tag", "tags", "tags_done")
    migrate_media(dc, mc, state)
    migrate_posts(dc, mc, ms, state)
    migrate_pages(dc, mc, ms, state)

    import json
    discovery = json.loads(Path(args.discovery_file).read_text(encoding="utf-8"))
    migrate_custom_post_types(dc, mc, ms, state, discovery)
    migrate_site_settings(dc, state, discovery)
    migrate_nav_menus(dc, state, discovery)
    migrate_relationships(dc, mc, ms, state, discovery)


if __name__ == "__main__":
    main()
