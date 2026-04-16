#!/usr/bin/env python3
"""
WordPress to Directus Migration Script.

Migrates content from WordPress MySQL to Directus REST API.
Handles: authors, categories, tags, media, posts, pages, and all relationships.

Prerequisites:
  - Docker Compose running with wordpress_db and directus services
  - Directus schema already created (run migrate.sh first)
  - Python 3.8+ (uses only stdlib: urllib, json, subprocess)

Usage:
  PYTHONUNBUFFERED=1 python scripts/wp_to_directus.py

Environment variables (optional):
  DIRECTUS_URL    - Default: http://localhost:8055
  DIRECTUS_TOKEN  - Default: migration-admin-token
  WP_DB_SERVICE   - Docker Compose service name. Default: wordpress_db
  WP_DB_USER      - Default: wp_user
  WP_DB_PASSWORD  - Default: wp_password
  WP_DB_NAME      - Default: wordpress
  WP_HOST_URL     - WordPress URL as seen from host. Default: http://localhost:8080
  WP_INTERNAL_URL - WordPress URL as seen from Directus container. Default: http://wordpress:80
"""

import json
import subprocess
import sys
import os
from urllib.request import Request, urlopen
from urllib.error import HTTPError

# --- Configuration ---
DIRECTUS_URL = os.environ.get("DIRECTUS_URL", "http://localhost:8055")
DIRECTUS_TOKEN = os.environ.get("DIRECTUS_TOKEN", "migration-admin-token")
WP_DB_SERVICE = os.environ.get("WP_DB_SERVICE", "wordpress_db")
WP_DB_USER = os.environ.get("WP_DB_USER", "wp_user")
WP_DB_PASSWORD = os.environ.get("WP_DB_PASSWORD", "wp_password")
WP_DB_NAME = os.environ.get("WP_DB_NAME", "wordpress")
WP_HOST_URL = os.environ.get("WP_HOST_URL", "http://localhost:8080")
WP_INTERNAL_URL = os.environ.get("WP_INTERNAL_URL", "http://wordpress:80")

# --- Encoding fix for Windows ---
os.environ["PYTHONIOENCODING"] = "utf-8"
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

# Change to project root (where docker-compose.yml lives)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.join(SCRIPT_DIR, "..")
os.chdir(PROJECT_DIR)


# =============================================================================
# Directus API helpers (stdlib only - no requests dependency)
# =============================================================================

def api_request(method, endpoint, data=None):
    url = f"{DIRECTUS_URL}{endpoint}"
    body = json.dumps(data).encode("utf-8") if data else None
    req = Request(url, data=body, method=method)
    req.add_header("Authorization", f"Bearer {DIRECTUS_TOKEN}")
    if body:
        req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")[:300]
        print(f"  API ERROR {e.code} {method} {endpoint}: {err}")
        return None


def api_get(endpoint):
    r = api_request("GET", endpoint)
    return r.get("data") if r else None


def api_post(endpoint, data):
    r = api_request("POST", endpoint, data)
    return r.get("data") if r else None


def api_patch(endpoint, data):
    r = api_request("PATCH", endpoint, data)
    return r.get("data") if r else None


def api_delete(endpoint):
    return api_request("DELETE", endpoint)


# =============================================================================
# WordPress MySQL helpers
# =============================================================================

def mysql_query(sql):
    """Run query, return rows as list of lists. Do NOT use for fields with newlines."""
    result = subprocess.run(
        ["docker", "compose", "exec", "-T", WP_DB_SERVICE,
         "mysql", f"-u{WP_DB_USER}", f"-p{WP_DB_PASSWORD}", WP_DB_NAME,
         "--skip-column-names", "--batch", "--raw"],
        input=sql.encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    try:
        out = result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        out = result.stdout.decode("latin-1")
    return [line.split("\t") for line in out.strip().split("\n") if line]


def mysql_json(sql):
    """Run query that returns a single JSON value (use JSON_OBJECT in the SQL)."""
    result = subprocess.run(
        ["docker", "compose", "exec", "-T", WP_DB_SERVICE,
         "mysql", f"-u{WP_DB_USER}", f"-p{WP_DB_PASSWORD}", WP_DB_NAME,
         "--skip-column-names", "--batch", "--raw"],
        input=sql.encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    try:
        out = result.stdout.decode("utf-8").strip()
    except UnicodeDecodeError:
        out = result.stdout.decode("latin-1").strip()
    if not out:
        return {}
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {}


def get_meta(post_id, key):
    rows = mysql_query(
        f"SELECT meta_value FROM wp_postmeta WHERE post_id={post_id} AND meta_key='{key}' LIMIT 1;"
    )
    return rows[0][0] if rows else None


# =============================================================================
# Mapping helpers
# =============================================================================

def load_directus_map(collection):
    """Load wp_original_id -> directus_id mapping for a collection."""
    items = api_get(f"/items/{collection}?fields=id,wp_original_id&limit=-1")
    if not items:
        return {}
    return {it["wp_original_id"]: it["id"] for it in items if it.get("wp_original_id")}


def load_file_map():
    """Load file title -> directus file UUID mapping."""
    files = api_get("/files?fields=id,title&limit=-1")
    if not files:
        return {}
    return {f["title"]: f["id"] for f in files if f.get("title")}


# =============================================================================
# Migration phases
# =============================================================================

def migrate_authors(author_map):
    print("\n=== Authors ===")
    rows = mysql_query("SELECT ID, user_login, user_email, display_name FROM wp_users;")
    for row in rows:
        wp_id = int(row[0])
        if wp_id in author_map:
            print(f"  ~ WP:{wp_id} exists -> Directus:{author_map[wp_id]}")
            continue
        result = api_post("/items/authors", {
            "name": row[3], "email": row[2], "slug": row[1], "wp_original_id": wp_id,
        })
        if result:
            author_map[wp_id] = result["id"]
            print(f"  + {row[3]} (WP:{wp_id} -> D:{result['id']})")
    return author_map


def migrate_taxonomy(taxonomy, collection, tax_map):
    print(f"\n=== {collection.title()} ===")
    sql = f"""SELECT t.term_id, t.name, t.slug, IFNULL(tt.description,'')
    FROM wp_terms t JOIN wp_term_taxonomy tt ON t.term_id = tt.term_id
    WHERE tt.taxonomy = '{taxonomy}';"""
    rows = mysql_query(sql)
    for row in rows:
        wp_id = int(row[0])
        if wp_id in tax_map:
            print(f"  ~ WP:{wp_id} exists -> Directus:{tax_map[wp_id]}")
            continue
        data = {"name": row[1], "slug": row[2], "wp_original_id": wp_id}
        if len(row) > 3 and row[3]:
            data["description"] = row[3]
        result = api_post(f"/items/{collection}", data)
        if result:
            tax_map[wp_id] = result["id"]
            print(f"  + {row[1]} (WP:{wp_id} -> D:{result['id']})")
    return tax_map


def migrate_media(media_map):
    print("\n=== Media ===")
    rows = mysql_query(
        "SELECT ID, post_title, guid, post_mime_type FROM wp_posts WHERE post_type='attachment';"
    )
    file_titles = load_file_map()
    for row in rows:
        wp_id = int(row[0])
        title = row[1]
        # Check if already imported (by title match)
        if title in file_titles:
            media_map[wp_id] = file_titles[title]
            print(f"  ~ {title} WP:{wp_id} exists -> D:{file_titles[title]}")
            continue
        # Convert host URL to Docker internal URL
        internal_url = row[2].replace(WP_HOST_URL, WP_INTERNAL_URL)
        result = api_post("/files/import", {"url": internal_url, "data": {"title": title}})
        if result:
            media_map[wp_id] = result["id"]
            print(f"  + {title} (WP:{wp_id} -> D:{result['id']})")
        else:
            print(f"  X {title} (WP:{wp_id}) FAILED")
    return media_map


def migrate_posts(author_map, media_map, post_map):
    print("\n=== Posts ===")
    # Fetch metadata only (no content — newlines break tab-split parsing)
    rows = mysql_query("""SELECT ID, post_author, post_date, post_title, post_name,
        post_status, post_modified
        FROM wp_posts WHERE post_type='post' AND post_status IN ('publish','draft')
        ORDER BY ID;""")

    for row in rows:
        wp_id = int(row[0])
        if wp_id in post_map:
            print(f"  ~ WP:{wp_id} exists -> Directus:{post_map[wp_id]}")
            continue

        # Fetch content via JSON_OBJECT to preserve newlines
        content = mysql_json(
            f"SELECT JSON_OBJECT('c', post_content, 'e', post_excerpt) FROM wp_posts WHERE ID={wp_id};"
        )
        status = "published" if row[5] == "publish" else "draft"
        author_id = author_map.get(int(row[1]))

        # Featured image
        thumb_id = get_meta(wp_id, "_thumbnail_id")
        featured = media_map.get(int(thumb_id)) if thumb_id else None

        # Custom fields
        source_url = get_meta(wp_id, "source_url")
        reading_time = get_meta(wp_id, "reading_time")
        difficulty = get_meta(wp_id, "difficulty_level")
        is_feat = get_meta(wp_id, "is_featured")

        data = {
            "title": row[3], "slug": row[4],
            "content": content.get("c", ""),
            "excerpt": content.get("e") or None,
            "status": status,
            "published_date": row[2], "modified_date": row[6],
            "author": author_id, "wp_original_id": wp_id,
        }
        if featured:
            data["featured_image"] = featured
        if source_url:
            data["source_url"] = source_url
        if reading_time:
            data["reading_time"] = int(reading_time)
        if difficulty:
            data["difficulty_level"] = difficulty
        if is_feat:
            data["is_featured"] = bool(int(is_feat))

        result = api_post("/items/posts", data)
        if result:
            post_map[wp_id] = result["id"]
            print(f"  + {row[3]} (WP:{wp_id} -> D:{result['id']}) [{status}]")
        else:
            print(f"  X {row[3]} (WP:{wp_id}) FAILED")
    return post_map


def migrate_pages(author_map, page_map):
    print("\n=== Pages ===")
    rows = mysql_query("""SELECT ID, post_author, post_date, post_title, post_name,
        post_status, menu_order, post_parent
        FROM wp_posts WHERE post_type='page' AND post_status IN ('publish','draft')
        ORDER BY ID;""")

    parents = {}  # wp_id -> wp_parent_id

    for row in rows:
        wp_id = int(row[0])
        wp_parent = int(row[7]) if row[7] else 0
        parents[wp_id] = wp_parent

        if wp_id in page_map:
            print(f"  ~ WP:{wp_id} exists -> Directus:{page_map[wp_id]}")
            continue

        content = mysql_json(
            f"SELECT JSON_OBJECT('c', post_content) FROM wp_posts WHERE ID={wp_id};"
        )
        status = "published" if row[5] == "publish" else "draft"

        data = {
            "title": row[3], "slug": row[4],
            "content": content.get("c", ""),
            "status": status, "published_date": row[2],
            "author": author_map.get(int(row[1])),
            "menu_order": int(row[6]) if row[6] else 0,
            "wp_original_id": wp_id,
        }
        result = api_post("/items/pages", data)
        if result:
            page_map[wp_id] = result["id"]
            print(f"  + {row[3]} (WP:{wp_id} -> D:{result['id']}) [{status}]")
        else:
            print(f"  X {row[3]} (WP:{wp_id}) FAILED")

    # Second pass: parent references
    print("\n  Setting parent references...")
    for wp_id, wp_parent in parents.items():
        if wp_parent > 0:
            d_page = page_map.get(wp_id)
            d_parent = page_map.get(wp_parent)
            if d_page and d_parent:
                api_patch(f"/items/pages/{d_page}", {"parent_page": d_parent})
                print(f"  + Page D:{d_page} -> Parent D:{d_parent}")

    return page_map


def migrate_relationships(post_map, category_map, tag_map):
    print("\n=== Post-Category Relationships ===")
    rows = mysql_query("""SELECT tr.object_id, tt.term_id
        FROM wp_term_relationships tr
        JOIN wp_term_taxonomy tt ON tr.term_taxonomy_id = tt.term_taxonomy_id
        WHERE tt.taxonomy='category' AND tr.object_id IN
        (SELECT ID FROM wp_posts WHERE post_type='post' AND post_status IN ('publish','draft'));""")
    for r in rows:
        dp = post_map.get(int(r[0]))
        dc = category_map.get(int(r[1]))
        if dp and dc:
            api_post("/items/posts_categories", {"posts_id": dp, "categories_id": dc})
            print(f"  + Post D:{dp} -> Cat D:{dc}")

    print("\n=== Post-Tag Relationships ===")
    rows = mysql_query("""SELECT tr.object_id, tt.term_id
        FROM wp_term_relationships tr
        JOIN wp_term_taxonomy tt ON tr.term_taxonomy_id = tt.term_taxonomy_id
        WHERE tt.taxonomy='post_tag' AND tr.object_id IN
        (SELECT ID FROM wp_posts WHERE post_type='post' AND post_status IN ('publish','draft'));""")
    for r in rows:
        dp = post_map.get(int(r[0]))
        dt = tag_map.get(int(r[1]))
        if dp and dt:
            api_post("/items/posts_tags", {"posts_id": dp, "tags_id": dt})
            print(f"  + Post D:{dp} -> Tag D:{dt}")


def verify():
    print("\n" + "=" * 50)
    print("  VERIFICATION")
    print("=" * 50)

    wp_posts = mysql_query("SELECT COUNT(*) FROM wp_posts WHERE post_type='post' AND post_status IN ('publish','draft');")[0][0]
    wp_pages = mysql_query("SELECT COUNT(*) FROM wp_posts WHERE post_type='page' AND post_status IN ('publish','draft');")[0][0]

    def cnt(col):
        d = api_get(f"/items/{col}?aggregate[count]=*")
        return d[0]["count"] if d else "?"

    def cnt_files():
        d = api_get("/files?aggregate[count]=*")
        return d[0]["count"] if d else "?"

    print(f"\nWordPress: {wp_posts} posts, {wp_pages} pages")
    print(f"Directus:  {cnt('posts')} posts, {cnt('pages')} pages")
    print(f"           {cnt('authors')} authors, {cnt('categories')} categories, {cnt('tags')} tags")
    print(f"           {cnt('posts_categories')} post-cat links, {cnt('posts_tags')} post-tag links")
    print(f"           {cnt_files()} files")
    print(f"\nDirectus admin: {DIRECTUS_URL}")


# =============================================================================
# Main
# =============================================================================

def main():
    print("=" * 50)
    print("  WordPress -> Directus Migration")
    print("=" * 50)

    # Load existing mappings (supports re-runs / idempotency)
    author_map = load_directus_map("authors")
    category_map = load_directus_map("categories")
    tag_map = load_directus_map("tags")
    post_map = load_directus_map("posts")
    page_map = load_directus_map("pages")

    print(f"\nExisting items: {len(author_map)} authors, {len(category_map)} cats, "
          f"{len(tag_map)} tags, {len(post_map)} posts, {len(page_map)} pages")

    # Migrate in dependency order
    author_map = migrate_authors(author_map)
    category_map = migrate_taxonomy("category", "categories", category_map)
    tag_map = migrate_taxonomy("post_tag", "tags", tag_map)

    media_map = {}
    migrate_media(media_map)

    post_map = migrate_posts(author_map, media_map, post_map)
    page_map = migrate_pages(author_map, page_map)
    migrate_relationships(post_map, category_map, tag_map)

    verify()
    print("\nDone!")


if __name__ == "__main__":
    main()
