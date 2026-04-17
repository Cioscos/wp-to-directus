# wp-to-directus

Claude Code plugin that migrates WordPress content to [Directus](https://directus.io/) headless CMS.

## What it does

Drives a resumable state machine through:

1. **env_check** — validate `.env`, ping connections
2. **mcp_install** — generate `.mcp.json` for WordPress MySQL + Directus Postgres MCP servers
3. **discovery** — scan plugins, custom post types, taxonomies, meta keys
4. **schema** — create Directus collections + relations via REST API
5. **migrate** — authors → taxonomies → media → posts → pages → custom types → M2M junctions
6. **verify** — count WP vs Directus, spot-check content
7. **report** — generate `MIGRATION_REPORT.md`

Supports a **bundled Docker test stack** (WordPress + MySQL + Directus + PostgreSQL) via `mode=test`.

## Installation

```bash
/plugin install wp-to-directus
```

## Usage

From your project root:

```bash
/wp-to-directus
```

The skill will guide you through the entire migration. State is persisted in `.claude/skills/wp-to-directus/state/` so the process is fully resumable.

## First run (test mode)

```bash
# Start the Docker stack
docker compose up -d

# Seed WordPress with sample content
bash .claude/skills/wp-to-directus/skills/wp-to-directus/scripts/seed-wordpress.sh

# Invoke the skill
/wp-to-directus
```

## Requirements

- Docker (for test mode)
- Python 3.8+
- Claude Code with MCP support

## License

MIT
