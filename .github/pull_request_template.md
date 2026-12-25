## Summary

<!-- What does this pull request change, and why? Link related issues with "Fixes #123". -->

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Documentation
- [ ] Tests only
- [ ] Refactoring / cleanup

## How was it tested?

<!-- Exact commands you ran and what you saw. UI changes: say which browser and flow you clicked through. -->

- [ ] `python -m pytest -rs` passes locally
- [ ] `ruff check ibi tests` passes
- [ ] `bandit -q -r ibi -c pyproject.toml -ll` reports nothing new

## Checklist

- [ ] I ran the affected feature for real (not only the unit tests), and anything I could not test is stated above.
- [ ] New behaviour that touches tools, the web server, files or the desktop respects the permission policies and the loopback/token rules.
- [ ] No secrets, tokens, personal data, local models or private screenshots are included.
- [ ] I did not claim an untested feature works, and I did not invent benchmarks or adoption numbers.
- [ ] Attribution in `NOTICE`, `LICENSE` and `UPSTREAM.md` stays accurate if this change touches upstream-derived code.
