# An installed copy keeps its files in one folder per user

Status: accepted
Date: 2026-12-26

## Context

The default paths were relative, so the program worked only when it was started inside a copy of the repository. The example files were not part of the package, and the messages pointed to them. Somebody who installs the program as a tool has neither the copy nor the examples.

## Decision

* An installed copy keeps the profile, the configuration, the token file and the database in one folder per user: `~/.jobranker`, on Windows `jobranker` in the application data folder. The layout inside is the one of the repository.
* A command started in a copy of the repository, or in a folder below it, uses the files of the copy. The copy has to belong to the account that runs the command and must not be a shared folder such as `/tmp`, because another account could plant one there. No other folder counts. A name such as `config/companies.yaml` can belong to another program, and private files would then end up in its folder.
* No file is moved or copied between the two places.
* `jobrank init` creates the missing files from examples inside the package and an empty database. It opens each file in a mode that fails when the name is taken, so it cannot overwrite one, and it removes a file that it could not finish. Only the owner can read the new files and the folder of the user, also when that folder existed before.
* The example searches are switched off, because every search is billed.
* `jobrank init` runs the same check of Claude Code as the judge. A failed check is reported and does not fail the command, because collecting, the rules and the dashboard work without a model.
* The example files live in the package only. A test builds the wheel from a copy with private files planted in it and compares the content with the list of files in git.

## Consequences

* A folder that is no copy of the repository no longer supplies its files by itself. They are named with options such as `--profile` and `--db`.
* The program has no login of its own. Every person signs in inside Claude Code with their own account, and their calls count against their own plan.
* The folder a command uses depends on where it is started. `jobrank init` prints the folder, and a message about a missing file in the folder of the user names its full path.
* A person who works in a copy and also has an installed tool has two separate sets of files.
* The test of the package needs `uv` and is skipped without it.
