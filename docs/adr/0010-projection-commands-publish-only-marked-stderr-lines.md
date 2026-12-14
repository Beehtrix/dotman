# Projection commands publish only marked stderr lines

A custom Render, Capture or comparison command tells the user something by printing a stderr line that starts with `dotman-warning:` and exiting 0. Dotman turns each such line into a `projection-warning` diagnostic on the target and keeps the rest of the command's stderr private, as before.

Projection stderr is private because it can carry payload bytes, such as a decrypted secret echoed by a failing tool, and the private staging paths of Sync Proposals and protected inputs. Commit c795dc4 stopped scrubbing staging paths out of it and dropped it instead, because scrubbing cannot find payload bytes. A command that renders a correct file but must warn the user, such as one that picks a GPU without a Vulkan driver (#399), therefore had no way to be heard: failing would discard correct output.

A marker keeps the contract: text leaves the run only when the command's author addressed it to the user, so dotman publishes it as written, without scrubbing. Noisy tools stay quiet, since `gpg --decrypt` prints `gpg: encrypted with ...` on every success, and run by hand the marked line still shows on the terminal. A failed run's warnings are dropped so that a note printed before the failure never reads as its cause.

A failing command explains itself the same way: each stderr line that starts with `dotman-error:` in a run that exits non-zero ends the failure message, which otherwise shows only the exit status. The two markers never cross over: `dotman-error:` lines in a successful run are ignored, and `dotman-warning:` lines in a failed run are dropped.

Rejected:

- Publishing all stderr of a successful run. It breaks the private contract and turns every gpg-backed target into a warning on every run.
- A per-target `warn_on_stderr` flag. It adds configuration and still publishes raw stderr, chatter of wrapped tools included.
- A side-channel file named in `DOTMAN_WARNING_FILE`. Stricter, since dotman never reads stderr, but a script then needs a fallback to show its warning when run by hand, which authors rely on to debug.
