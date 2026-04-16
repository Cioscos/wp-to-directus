#!/bin/bash
# WP-to-Directus skill installer
#
# Copies bundled templates and scripts from the skill directory into the
# current project root. Idempotent: skips files that already exist.
#
# Usage (from project root):
#   bash .claude/skills/wp-to-directus/setup.sh
#
# Or:
#   cd /path/to/project && bash /path/to/skill/setup.sh

set -e

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(pwd)"

echo "=============================================="
echo "  WP-to-Directus Skill Setup"
echo "=============================================="
echo "  Skill:   $SKILL_DIR"
echo "  Project: $PROJECT_DIR"
echo ""

copy_if_missing() {
  local src="$1"
  local dst="$2"
  if [ -e "$dst" ]; then
    echo "  ~ Skip (exists): $dst"
  else
    mkdir -p "$(dirname "$dst")"
    cp "$src" "$dst"
    echo "  + Copied: $dst"
  fi
}

copy_dir_if_missing() {
  local src="$1"
  local dst="$2"
  if [ -e "$dst" ]; then
    echo "  ~ Skip (exists): $dst"
  else
    cp -r "$src" "$dst"
    echo "  + Copied dir: $dst"
  fi
}

echo "[1/3] Templates"
copy_if_missing "$SKILL_DIR/templates/docker-compose.yml" "$PROJECT_DIR/docker-compose.yml"
copy_if_missing "$SKILL_DIR/templates/.env.example" "$PROJECT_DIR/.env"

echo ""
echo "[2/3] Scripts"
copy_dir_if_missing "$SKILL_DIR/scripts" "$PROJECT_DIR/scripts"

echo ""
echo "[3/3] Optional MCP config (read-only WordPress DB access)"
if [ -e "$PROJECT_DIR/.mcp.json" ]; then
  echo "  ~ Skip (exists): $PROJECT_DIR/.mcp.json"
else
  cat > "$PROJECT_DIR/.mcp.json" <<'EOF'
{
  "mcpServers": {
    "wordpress-db": {
      "command": "npx",
      "args": ["-y", "@bytebase/dbhub@latest", "--transport", "stdio",
               "--dsn", "mysql://wp_user:wp_password@localhost:3307/wordpress"]
    }
  }
}
EOF
  echo "  + Created: $PROJECT_DIR/.mcp.json"
  echo "    (update MySQL DSN credentials if .env passwords differ)"
fi

echo ""
echo "=============================================="
echo "  Setup complete"
echo "=============================================="
echo ""
echo "Next steps:"
echo "  1. Edit .env — set MYSQL/POSTGRES passwords and DIRECTUS_ADMIN_TOKEN"
echo "  2. Start stack:   docker compose up -d"
echo "  3. (Test only)    bash scripts/seed-wordpress.sh"
echo "  4. Create schema: bash scripts/migrate.sh"
echo "  5. Migrate data:  PYTHONUNBUFFERED=1 python scripts/wp_to_directus.py"
echo ""
echo "Directus admin: http://localhost:8055"
