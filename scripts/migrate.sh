#!/bin/bash
# WordPress to Directus Migration — Schema Creation Only
#
# Creates Directus collections, fields, and M2M relationships.
# After this runs, migrate content via: python scripts/wp_to_directus.py
#
# Content migration moved to Python because bash+mysql tab-separated
# output escapes newlines, producing literal \n chars in migrated content.
set -e

DIRECTUS_URL="http://localhost:8055"
DIRECTUS_TOKEN="migration-admin-token"
AUTH_HEADER="Authorization: Bearer $DIRECTUS_TOKEN"

MYSQL_CMD="docker compose exec -T wordpress_db mysql -uwp_user -pwp_password wordpress --skip-column-names --raw -e"

# Helper function for Directus API calls
directus_post() {
  local endpoint="$1"
  local data="$2"
  curl -s -X POST "$DIRECTUS_URL$endpoint" \
    -H "$AUTH_HEADER" \
    -H "Content-Type: application/json" \
    -d "$data"
}

directus_patch() {
  local endpoint="$1"
  local data="$2"
  curl -s -X PATCH "$DIRECTUS_URL$endpoint" \
    -H "$AUTH_HEADER" \
    -H "Content-Type: application/json" \
    -d "$data"
}

directus_get() {
  local endpoint="$1"
  curl -s "$DIRECTUS_URL$endpoint" -H "$AUTH_HEADER"
}

mysql_query() {
  $MYSQL_CMD "$1" 2>/dev/null
}

echo "============================================"
echo "  WordPress → Directus Migration"
echo "============================================"
echo ""

# =============================================
# STEP 1: Create Directus Collections
# =============================================
echo "=== Step 1: Creating Directus collections ==="

# 1a. Authors collection
echo "Creating 'authors' collection..."
directus_post "/collections" '{
  "collection": "authors",
  "meta": {
    "icon": "person",
    "note": "Migrated from WordPress wp_users"
  },
  "schema": {},
  "fields": [
    {
      "field": "id",
      "type": "integer",
      "meta": { "hidden": true, "readonly": true, "interface": "input", "special": null },
      "schema": { "is_primary_key": true, "has_auto_increment": true }
    },
    {
      "field": "name",
      "type": "string",
      "meta": { "interface": "input", "note": "Display name" },
      "schema": { "max_length": 255 }
    },
    {
      "field": "email",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 255 }
    },
    {
      "field": "slug",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 255 }
    },
    {
      "field": "wp_original_id",
      "type": "integer",
      "meta": { "interface": "input", "note": "Original WordPress user ID" },
      "schema": {}
    }
  ]
}' > /dev/null
echo "  ✓ authors"

# 1b. Categories collection
echo "Creating 'categories' collection..."
directus_post "/collections" '{
  "collection": "categories",
  "meta": {
    "icon": "folder",
    "note": "Migrated from WordPress categories"
  },
  "schema": {},
  "fields": [
    {
      "field": "id",
      "type": "integer",
      "meta": { "hidden": true, "readonly": true, "interface": "input", "special": null },
      "schema": { "is_primary_key": true, "has_auto_increment": true }
    },
    {
      "field": "name",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 255 }
    },
    {
      "field": "slug",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 255 }
    },
    {
      "field": "description",
      "type": "text",
      "meta": { "interface": "input-multiline" },
      "schema": {}
    },
    {
      "field": "wp_original_id",
      "type": "integer",
      "meta": { "interface": "input" },
      "schema": {}
    }
  ]
}' > /dev/null
echo "  ✓ categories"

# 1c. Tags collection
echo "Creating 'tags' collection..."
directus_post "/collections" '{
  "collection": "tags",
  "meta": {
    "icon": "label",
    "note": "Migrated from WordPress tags"
  },
  "schema": {},
  "fields": [
    {
      "field": "id",
      "type": "integer",
      "meta": { "hidden": true, "readonly": true, "interface": "input", "special": null },
      "schema": { "is_primary_key": true, "has_auto_increment": true }
    },
    {
      "field": "name",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 255 }
    },
    {
      "field": "slug",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 255 }
    },
    {
      "field": "wp_original_id",
      "type": "integer",
      "meta": { "interface": "input" },
      "schema": {}
    }
  ]
}' > /dev/null
echo "  ✓ tags"

# 1d. Posts collection
echo "Creating 'posts' collection..."
directus_post "/collections" '{
  "collection": "posts",
  "meta": {
    "icon": "article",
    "note": "Migrated from WordPress posts"
  },
  "schema": {},
  "fields": [
    {
      "field": "id",
      "type": "integer",
      "meta": { "hidden": true, "readonly": true, "interface": "input", "special": null },
      "schema": { "is_primary_key": true, "has_auto_increment": true }
    },
    {
      "field": "title",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 500 }
    },
    {
      "field": "slug",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 500 }
    },
    {
      "field": "content",
      "type": "text",
      "meta": { "interface": "input-rich-text-html" },
      "schema": {}
    },
    {
      "field": "excerpt",
      "type": "text",
      "meta": { "interface": "input-multiline" },
      "schema": {}
    },
    {
      "field": "status",
      "type": "string",
      "meta": {
        "interface": "select-dropdown",
        "options": { "choices": [
          {"text": "Published", "value": "published"},
          {"text": "Draft", "value": "draft"},
          {"text": "Archived", "value": "archived"}
        ]}
      },
      "schema": { "max_length": 50, "default_value": "draft" }
    },
    {
      "field": "published_date",
      "type": "timestamp",
      "meta": { "interface": "datetime" },
      "schema": {}
    },
    {
      "field": "modified_date",
      "type": "timestamp",
      "meta": { "interface": "datetime" },
      "schema": {}
    },
    {
      "field": "author",
      "type": "integer",
      "meta": { "interface": "select-dropdown-m2o", "special": ["m2o"] },
      "schema": { "foreign_key_table": "authors", "foreign_key_column": "id" }
    },
    {
      "field": "featured_image",
      "type": "uuid",
      "meta": { "interface": "file-image", "special": ["file"] },
      "schema": {}
    },
    {
      "field": "source_url",
      "type": "string",
      "meta": { "interface": "input", "note": "Custom field from WordPress" },
      "schema": { "max_length": 500 }
    },
    {
      "field": "reading_time",
      "type": "integer",
      "meta": { "interface": "input", "note": "Reading time in minutes" },
      "schema": {}
    },
    {
      "field": "difficulty_level",
      "type": "string",
      "meta": {
        "interface": "select-dropdown",
        "options": { "choices": [
          {"text": "Beginner", "value": "beginner"},
          {"text": "Intermediate", "value": "intermediate"},
          {"text": "Advanced", "value": "advanced"}
        ]}
      },
      "schema": { "max_length": 50 }
    },
    {
      "field": "is_featured",
      "type": "boolean",
      "meta": { "interface": "boolean" },
      "schema": { "default_value": false }
    },
    {
      "field": "wp_original_id",
      "type": "integer",
      "meta": { "interface": "input", "note": "Original WordPress post ID" },
      "schema": {}
    }
  ]
}' > /dev/null
echo "  ✓ posts"

# 1e. Pages collection
echo "Creating 'pages' collection..."
directus_post "/collections" '{
  "collection": "pages",
  "meta": {
    "icon": "description",
    "note": "Migrated from WordPress pages"
  },
  "schema": {},
  "fields": [
    {
      "field": "id",
      "type": "integer",
      "meta": { "hidden": true, "readonly": true, "interface": "input", "special": null },
      "schema": { "is_primary_key": true, "has_auto_increment": true }
    },
    {
      "field": "title",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 500 }
    },
    {
      "field": "slug",
      "type": "string",
      "meta": { "interface": "input" },
      "schema": { "max_length": 500 }
    },
    {
      "field": "content",
      "type": "text",
      "meta": { "interface": "input-rich-text-html" },
      "schema": {}
    },
    {
      "field": "status",
      "type": "string",
      "meta": {
        "interface": "select-dropdown",
        "options": { "choices": [
          {"text": "Published", "value": "published"},
          {"text": "Draft", "value": "draft"}
        ]}
      },
      "schema": { "max_length": 50, "default_value": "draft" }
    },
    {
      "field": "published_date",
      "type": "timestamp",
      "meta": { "interface": "datetime" },
      "schema": {}
    },
    {
      "field": "author",
      "type": "integer",
      "meta": { "interface": "select-dropdown-m2o", "special": ["m2o"] },
      "schema": { "foreign_key_table": "authors", "foreign_key_column": "id" }
    },
    {
      "field": "parent_page",
      "type": "integer",
      "meta": { "interface": "select-dropdown-m2o", "special": ["m2o"] },
      "schema": { "foreign_key_table": "pages", "foreign_key_column": "id" }
    },
    {
      "field": "menu_order",
      "type": "integer",
      "meta": { "interface": "input" },
      "schema": { "default_value": 0 }
    },
    {
      "field": "wp_original_id",
      "type": "integer",
      "meta": { "interface": "input", "note": "Original WordPress page ID" },
      "schema": {}
    }
  ]
}' > /dev/null
echo "  ✓ pages"

# 1f. Junction tables for M2M relationships
echo "Creating 'posts_categories' junction..."
directus_post "/collections" '{
  "collection": "posts_categories",
  "meta": {
    "icon": "import_export",
    "hidden": true,
    "note": "Junction table: posts <-> categories"
  },
  "schema": {},
  "fields": [
    {
      "field": "id",
      "type": "integer",
      "meta": { "hidden": true, "readonly": true },
      "schema": { "is_primary_key": true, "has_auto_increment": true }
    },
    {
      "field": "posts_id",
      "type": "integer",
      "meta": { "hidden": true },
      "schema": { "foreign_key_table": "posts", "foreign_key_column": "id" }
    },
    {
      "field": "categories_id",
      "type": "integer",
      "meta": { "hidden": true },
      "schema": { "foreign_key_table": "categories", "foreign_key_column": "id" }
    }
  ]
}' > /dev/null
echo "  ✓ posts_categories"

echo "Creating 'posts_tags' junction..."
directus_post "/collections" '{
  "collection": "posts_tags",
  "meta": {
    "icon": "import_export",
    "hidden": true,
    "note": "Junction table: posts <-> tags"
  },
  "schema": {},
  "fields": [
    {
      "field": "id",
      "type": "integer",
      "meta": { "hidden": true, "readonly": true },
      "schema": { "is_primary_key": true, "has_auto_increment": true }
    },
    {
      "field": "posts_id",
      "type": "integer",
      "meta": { "hidden": true },
      "schema": { "foreign_key_table": "posts", "foreign_key_column": "id" }
    },
    {
      "field": "tags_id",
      "type": "integer",
      "meta": { "hidden": true },
      "schema": { "foreign_key_table": "tags", "foreign_key_column": "id" }
    }
  ]
}' > /dev/null
echo "  ✓ posts_tags"

# Add M2M relationship fields to posts collection
echo "Adding M2M relationship fields..."
directus_post "/fields/posts" '{
  "field": "categories",
  "type": "alias",
  "meta": {
    "interface": "list-m2m",
    "special": ["m2m"],
    "options": { "enableCreate": false }
  }
}' > /dev/null

directus_post "/relations" '{
  "collection": "posts_categories",
  "field": "posts_id",
  "related_collection": "posts",
  "meta": { "one_field": "categories", "sort_field": null, "one_deselect_action": "nullify" },
  "schema": { "on_delete": "SET NULL" }
}' > /dev/null

directus_post "/relations" '{
  "collection": "posts_categories",
  "field": "categories_id",
  "related_collection": "categories",
  "meta": { "one_field": null, "sort_field": null, "one_deselect_action": "nullify" },
  "schema": { "on_delete": "SET NULL" }
}' > /dev/null

directus_post "/fields/posts" '{
  "field": "tags",
  "type": "alias",
  "meta": {
    "interface": "list-m2m",
    "special": ["m2m"],
    "options": { "enableCreate": false }
  }
}' > /dev/null

directus_post "/relations" '{
  "collection": "posts_tags",
  "field": "posts_id",
  "related_collection": "posts",
  "meta": { "one_field": "tags", "sort_field": null, "one_deselect_action": "nullify" },
  "schema": { "on_delete": "SET NULL" }
}' > /dev/null

directus_post "/relations" '{
  "collection": "posts_tags",
  "field": "tags_id",
  "related_collection": "tags",
  "meta": { "one_field": null, "sort_field": null, "one_deselect_action": "nullify" },
  "schema": { "on_delete": "SET NULL" }
}' > /dev/null

echo "  ✓ M2M relationships configured"
echo ""
# =============================================
# STEP 2: Verification
# =============================================
echo "============================================"
echo "  Migration Verification"
echo "============================================"

echo ""
echo "--- WordPress source counts ---"
echo "  Posts:      $(mysql_query "SELECT COUNT(*) FROM wp_posts WHERE post_type='post' AND post_status IN ('publish','draft');")"
echo "  Pages:      $(mysql_query "SELECT COUNT(*) FROM wp_posts WHERE post_type='page' AND post_status IN ('publish','draft');")"
echo "  Categories: $(mysql_query "SELECT COUNT(*) FROM wp_term_taxonomy WHERE taxonomy='category';")"
echo "  Tags:       $(mysql_query "SELECT COUNT(*) FROM wp_term_taxonomy WHERE taxonomy='post_tag';")"
echo "  Media:      $(mysql_query "SELECT COUNT(*) FROM wp_posts WHERE post_type='attachment';")"
echo "  Users:      $(mysql_query "SELECT COUNT(*) FROM wp_users;")"

echo ""
echo "--- Directus target counts ---"
authors_count=$(directus_get "/items/authors?aggregate[count]=*" | python -c "import sys,json; print(json.load(sys.stdin)['data'][0]['count'])" 2>/dev/null)
categories_count=$(directus_get "/items/categories?aggregate[count]=*" | python -c "import sys,json; print(json.load(sys.stdin)['data'][0]['count'])" 2>/dev/null)
tags_count=$(directus_get "/items/tags?aggregate[count]=*" | python -c "import sys,json; print(json.load(sys.stdin)['data'][0]['count'])" 2>/dev/null)
posts_count=$(directus_get "/items/posts?aggregate[count]=*" | python -c "import sys,json; print(json.load(sys.stdin)['data'][0]['count'])" 2>/dev/null)
pages_count=$(directus_get "/items/pages?aggregate[count]=*" | python -c "import sys,json; print(json.load(sys.stdin)['data'][0]['count'])" 2>/dev/null)
files_count=$(directus_get "/files?aggregate[count]=*" | python -c "import sys,json; print(json.load(sys.stdin)['data'][0]['count'])" 2>/dev/null)

echo "  Authors:    $authors_count"
echo "  Categories: $categories_count"
echo "  Tags:       $tags_count"
echo "  Posts:      $posts_count"
echo "  Pages:      $pages_count"
echo "  Files:      $files_count"

echo ""
echo "============================================"
echo "  Schema Ready"
echo "============================================"
echo ""
echo "Next step: migrate content via Python script:"
echo "  PYTHONUNBUFFERED=1 python scripts/wp_to_directus.py"
echo ""
echo "Directus admin panel: http://localhost:8055"
echo "Login: admin@example.com / admin123"
