## Summary

What changed and why. Link the issue this work closes, for example `Closes #6`.

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Documentation
- [ ] Refactor or maintenance

## Verification

- [ ] `python -m pytest backend/tests -q`
- [ ] `npm --prefix frontend run lint`
- [ ] `npm --prefix frontend run build`

## Review checklist

- [ ] All text, code, comments, tests, and reports are in English.
- [ ] No credentials, `.env` files, database files, or generated artifacts are included.
- [ ] Models are discovered from live providers; no model lists or telemetry values are hardcoded.
- [ ] Strict sequential execution is preserved: all models are unloaded before the next one loads, and memory release is verified.
- [ ] Public API changes are reflected in `README.md` and `docs/`.
- [ ] New behavior has tests where practical.

## Notes for reviewers

Anything that needs special attention, known limitations, or follow-up work.
