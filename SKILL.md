---
name: wp-to-directus
description: Use when migrating content from a WordPress site to Directus headless CMS. Covers Docker environment setup, WordPress schema discovery, Directus collection creation, and data migration with full relationship preservation. Triggers on WordPress migration, CMS migration, headless CMS transition, wp_posts to Directus, content migration automation.
---

# WordPress to Directus Migration

## Overview

Migrate WordPress content (posts, pages, media, taxonomies, custom fields) to Directus via a hybrid approach: **read WordPress MySQL directly**, **write to Directus via REST API only**. Never write to Directus PostgreSQL directly — it would corrupt Directus internal state.

## When to Use

- Migrating an existing WordPress site to Directus
- Setting up a new Directus instance with content from WordPress
- Automating CMS migration as part of a headless transition

**Not for:** WordPress-to-WordPress migration, Directus-to-Directus, or non-WordPress source CMS.

## Bundled Resources

This skill ships with ready-to-use scripts, templates, and an installer:

```
wp-to-directus/
├── SKILL.md
├── setup.sh                    # Idempotent installer — copies files into project
├── scripts/
│   ├── migrate.sh              # Directus schema creation (bash + curl)
│   ├── wp_to_directus.py       # Content migration (authors, posts, pages, M2M)
│   └── seed-wordpress.sh       # Seed test WordPress data (for evaluation only)
└── templates/
    ├── docker-compose.yml      # 4-service stack (WP+MySQL, Directus+PG)
    └── .env.example            # Env var template — copy to .env and edit
```

**Setup for a new project:**

Run the bundled installer from your project root:

```bash
bash .claude/skills/wp-to-directus/setup.sh
```

This copies `docker-compose.yml`, `.env` (from `.env.example`), `scripts/`, and `.mcp.json` into your project. Skips any file that already exists (idempotent). Then edit `.env` to set passwords and `DIRECTUS_ADMIN_TOKEN`.

If the skill is installed globally at `~/.claude/skills/wp-to-directus/`, replace path accordingly.

## Prerequisites

- Docker and Docker Compose
- Python 3.8+
- WordPress accessible via MySQL (locally or via Docker)
- Directus with a static admin token (`ADMIN_TOKEN` env var)

## Workflow

```dot
digraph migration {
  rankdir=TB;
  node [shape=box];
  
  env [label="1. Docker Environment\nWordPress+MySQL, Directus+PostgreSQL"];
  discover [label="2. Discovery\nScan wp_posts, wp_postmeta, wp_term_taxonomy"];
  schema [label="3. Create Directus Schema\ncollections, fields, M2M junctions"];
  data [label="4. Migrate Data\nauthors > categories > tags > media > posts > pages"];
  rels [label="5. Migrate Relationships\npost-category, post-tag, page hierarchy"];
  verify [label="6. Verify\nCompare counts, spot-check content"];
  
  env -> discover -> schema -> data -> rels -> verify;
}
```

## Schema Mapping

| WordPress | Directus | Notes |
|-----------|----------|-------|
| `wp_posts` (post_type='post') | `posts` collection | Separate collection per post_type |
| `wp_posts` (post_type='page') | `pages` collection | Self-referencing M2O for hierarchy |
| `wp_posts` (post_type='attachment') | `directus_files` | Import via `POST /files/import` |
| `wp_postmeta` (known keys) | Typed fields on posts/pages | Denormalize from EAV to columns |
| `wp_postmeta` (unknown keys) | `extra_meta` JSON field | Catch-all for rare meta |
| `wp_terms` + taxonomy='category' | `categories` collection | |
| `wp_terms` + taxonomy='post_tag' | `tags` collection | |
| `wp_term_relationships` | Junction tables (`posts_categories`, `posts_tags`) | M2M via Directus relations API |
| `wp_users` | `authors` collection | |
| `_thumbnail_id` in postmeta | `featured_image` M2O to `directus_files` | Map old attachment ID to new file UUID |

Every migrated collection gets a `wp_original_id` integer field for idempotency.

## Critical Pitfalls

### HTML content breaks tab-separated MySQL output
WordPress `post_content` contains newlines. The `--batch` MySQL flag splits rows by newline, corrupting multi-line HTML. **Fix:** Fetch content per-row using `JSON_OBJECT()`:
```sql
SELECT JSON_OBJECT('content', post_content, 'excerpt', post_excerpt)
FROM wp_posts WHERE ID=<id>;
```

### `--raw` flag required to avoid double-escape
MySQL's `--batch` mode escapes backslashes in output by default. JSON_OBJECT output already contains `\n` (2 chars) as JSON escape for newlines. Without `--raw`, MySQL escapes those backslashes again, producing `\\n` (3 chars) in stdout. Python `json.loads` then interprets `\\n` as literal `\n` (backslash+n, 2 chars), not a real newline. Result: migrated content has visible `\n` text instead of line breaks.

**Fix:** Always use `--batch --raw` together when piping JSON output:
```bash
mysql --skip-column-names --batch --raw -e "SELECT JSON_OBJECT(...)"
```

Do NOT migrate content via bash tab-separated pipelines — even with `--raw`, shell word-splitting on multi-line HTML is fragile. Use Python scripts with `subprocess` + `json.loads` for content migration. Reserve bash/curl for schema creation and simple count queries.

### Python on Windows: encoding and buffering
- Always set `PYTHONUNBUFFERED=1` and `PYTHONIOENCODING=utf-8`
- Call `sys.stdout.reconfigure(encoding="utf-8")` at script start
- Use `urllib.request` from stdlib, **not** the `requests` library (avoids version conflicts)

### Media import needs Docker internal hostname
WordPress files are at `http://localhost:8080/wp-content/uploads/...` on the host. Directus container can't reach `localhost`. **Fix:** Replace `localhost:8080` with the Docker service name `wordpress:80` in the URL passed to `POST /files/import`.

### Directus M2M requires 3 API calls
Creating a many-to-many relationship:
1. `POST /fields/{parent}` — alias field with `special: ["m2m"]`
2. `POST /relations` — junction.parent_id -> parent collection
3. `POST /relations` — junction.related_id -> related collection

### Directus API is slow (~3s per call)
Plan for this. Batch where possible. A migration of 100 posts with metadata + relationships = ~500+ API calls = ~25 minutes.

### Junction table duplicates on re-run
Main collections are idempotent via `wp_original_id` checks. Junction tables (`posts_categories`, `posts_tags`) are **not** — re-running the script creates duplicate relationship entries. **Fix:** Before migrating relationships, clear existing junction entries or add a pre-check query:
```python
existing = api_get(f"/items/posts_categories?filter[posts_id][_eq]={dp}&filter[categories_id][_eq]={dc}&limit=1")
if not existing: api_post(...)
```

### Serialized PHP in postmeta
Some `meta_value` entries contain PHP-serialized arrays (starting with `a:` or `s:`). Detect and convert to JSON, or store raw in the `extra_meta` field.

## Docker Environment

Use the `docker-compose.yml` and `.env` in the project root. Key services:

| Service | Image | Host Port | Purpose |
|---------|-------|-----------|---------|
| `wordpress_db` | mysql:8.0 | 3307 | WordPress database |
| `wordpress` | wordpress:latest | 8080 | WordPress CMS |
| `directus_db` | postgres:16-alpine | 5433 | Directus database |
| `directus` | directus/directus:latest | 8055 | Directus CMS |

All on shared network `cms_migration_net` so Directus can reach WordPress for media import.

## Running the Migration

### Phase 1: Schema creation (bash + curl)
Use `scripts/migrate.sh` for creating Directus collections **only** — collections, fields, M2M junctions, and relations. Bash/curl handles the large JSON collection definitions reliably. **Do not migrate content here** (see `--raw` pitfall above).

### Phase 2: Data migration (Python)
Use `scripts/wp_to_directus.py` for migrating all actual content (authors, categories, tags, media, posts, pages, relationships). Python handles HTML escaping and JSON construction correctly via `subprocess` + `json.loads` on MySQL JSON_OBJECT output.

```bash
# Full migration from scratch:
docker compose up -d
bash scripts/seed-wordpress.sh        # (only for test environments)
bash scripts/migrate.sh                # Create schema + migrate simple data
PYTHONUNBUFFERED=1 python scripts/wp_to_directus.py  # Migrate content + relationships
```

### Phase 3: Verify in Directus UI
Open `http://localhost:8055`, login with admin credentials, check each collection.

## Customization

### Adding custom post_type support
1. Add a discovery query: `SELECT DISTINCT post_type FROM wp_posts`
2. Create a new Directus collection for each custom type
3. Add it to the migration loop alongside posts/pages

### Adding custom taxonomy support
Same pattern as categories/tags — query `wp_term_taxonomy` for the taxonomy name, create a Directus collection, create a junction table.

### Handling custom meta_keys
1. Run discovery: `SELECT DISTINCT meta_key, COUNT(*) FROM wp_postmeta GROUP BY meta_key`
2. For frequent keys: add typed fields to the relevant collection
3. For rare keys: store in `extra_meta` JSON field

## MCP Server Setup (Optional)

For interactive database access during development, add to `.mcp.json`:
```json
{
  "mcpServers": {
    "wordpress-db": {
      "command": "npx",
      "args": ["-y", "@bytebase/dbhub@latest", "--transport", "stdio",
               "--dsn", "mysql://wp_user:wp_password@localhost:3307/wordpress"]
    }
  }
}
```
Requires session reload after adding.
