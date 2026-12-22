# AI Agents

PyLine ships a guide for AI coding agents (Claude Code, Codex, Cursor and others) inside the package, as `pyline/AGENTS.md`. It holds the rules, one complete example and the behaviour that surprises, and it always matches the installed version.

## Point Your Agent at It

Agents do not look inside installed packages on their own. Add this to your project's `AGENTS.md` or `CLAUDE.md`:

```markdown
## PyLine

This project uses PyLine (`pyline-core`) for commands, queries, transactions and events.
Before writing or changing handlers, middlewares, repositories or events, read the guide
of the installed version. This prints its path:

    python -c "import pyline; print(pyline.__path__[0] + '/AGENTS.md')"
```

Run the command with the Python of the project's virtual environment. Below it, note what is specific to your project: where the composition root is, which mediators exist, and whether events go through an outbox.

To work on PyLine itself, agents read [`AGENTS.md`](https://github.com/alpsakaci/pyline/blob/main/AGENTS.md) at the root of the repository instead.

The rest of this page is the guide.

--8<-- "src/pyline/AGENTS.md:guide"
