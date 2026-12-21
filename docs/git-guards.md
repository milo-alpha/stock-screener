# Git guards: self-contained folder, clean history

This project is one self-contained folder. Runtime state (`data/`: SQLite DB,
SEC/market caches, raw 13F archives, releases) and generated reports
(`outputs/`) live **inside** the project folder so the whole project can be
moved/transplanted as one unit — anything consumed or generated outside the
folder would be lost track of, risk being "cleansed" as clutter, and break
portability for community users.

They are gitignored (see `.gitignore`), so history stays code + tests + docs.
Gitignore alone is not a deletion guard, though: `git clean -fdx` targets
ignored files. Two guards close that hole without giving up self-containment:

## 1. Nested `.git` guard in `data/` and `outputs/`

Each of `data/` and `outputs/` contains its own (empty) `.git` directory,
created with:

```sh
git init data
git init outputs
```

`git clean -fdx` in the project root then **skips** both directories
("Skipping repository data/") — removing a nested repository requires a
second `-f` (`git clean -ffdx`), which nobody types by accident. Verified
locally: `git clean -fdxn` (dry run) does not list `data/` or `outputs/`.
As a side effect, the parent repo also refuses to stage files inside the
nested repos (`git add -f data/...` stages nothing).

Notes:

- The nested repos have no commits and track nothing; they exist purely as a
  clean-guard. Do not commit inside them.
- If you clone this repo fresh, `data/` and `outputs/` will not exist yet
  (they are gitignored). After the first run creates them, re-apply the guard:

  ```sh
  mkdir -p data outputs
  git init data
  git init outputs
  ```

- Residual risk remains: `git clean -ffdx`, `rm -rf`, or deleting the whole
  project folder will still destroy runtime state. Keep an off-folder backup
  of `data/` (the SQLite DB and raw archives are the authoritative state;
  `outputs/` is regenerable).

## 2. Pre-commit hook (`.githooks/pre-commit`)

Rejects any commit staging a file that is:

- under `data/` or `outputs/` (e.g. force-added with `git add -f`), or
- larger than 5 MiB (staged blob size).

Git does not enable tracked hooks automatically, so after cloning run once:

```sh
git config core.hooksPath .githooks
```

Verify it is active:

```sh
git config --get core.hooksPath   # -> .githooks
```

The hook is intentionally not bypass-proof (`git commit --no-verify` exists);
it exists to stop accidental `git add -f data/...` or a stray large generated
file from entering history, where removing it later means rewriting history.
