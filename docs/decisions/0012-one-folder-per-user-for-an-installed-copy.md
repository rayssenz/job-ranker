# An installed copy keeps its files in one folder per user

Status: accepted
Date: 2026-12-26

## Context

The default paths were relative, so the program worked only when it was started inside a copy of the repository. The example files were not part of the package, and the messages pointed to them. Somebody who installs the program as a tool has neither the copy nor the examples.

## Decision

* An installed copy keeps the profile, the configuration, the token file and the database in one folder per user: `~/.jobranker`, on Windows `jobranker` in the application data folder. The layout inside is the one of the repository.
* The current folder is used instead when it is a copy of the repository, or holds `config/companies.yaml`, `config/searches.yaml` or `data/ranker.db`. The paths are then relative as before. A `profile.yaml` alone does not count, because other programs use that name.
* No file is moved or copied between the two places.
* `jobrank init` creates the missing files from examples inside the package and an empty database. It opens each file in a mode that fails when the file exists, so it cannot overwrite one. A new folder can be opened by its owner only.
* `jobrank init` runs the same check of Claude Code as the judge. A failed check is reported and does not fail the command, because collecting, the rules and the dashboard work without a model.
* The example files live in the package only. A test builds the wheel from a copy with private files planted in it and compares the content with the list of files in git.

## Consequences

* The program has no login of its own. Every person signs in inside Claude Code with their own account, and their calls count against their own plan.
* The folder a command uses depends on where it is started. `jobrank init` prints the folder, and a message about a missing file names its full path.
* A person who works in a copy and also has an installed tool has two separate sets of files.
* The test of the package needs `uv` and is skipped without it.
