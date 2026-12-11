# Contributing

## Scope

Contributions should improve one or more of:
- `agents/`
- `skills/`
- `packs/`
- `docs/`
- `schemas/`

## Required checks

Before opening a pull request:

1. Run `python tooling/validate-definitions.py`.
2. Run `python tooling/check-consistency.py`.

`check-consistency.py` checks that pack references resolve, that every skill and agent has a
matching `SKILL.md` or `.agent.md` under `copilot-plugin/` with the same `name` and
`description`, and that all plugin manifests carry the same version. CI runs both checks.
`index.json` and `docs/skills.md` are generated and are not committed.

## Definition conventions

- Follow schemas in `schemas/`.
- Use clear, actionable `purpose` and `instructions`.
- Keep safety constraints explicit in `spec.constraints`.
- Add at least one usage example to each new definition.
- Keep identifiers stable once released.

## Review expectations

- Changes must be reviewed by at least one code owner.
- Breaking schema changes require a migration note in `docs/release-process.md`.
- New packs should reference existing agents/skills where possible.
