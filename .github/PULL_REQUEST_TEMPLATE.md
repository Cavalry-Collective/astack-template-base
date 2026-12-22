## What this changes

<!-- What the change does, and why. A reviewer should not have to read the diff to find out. -->

## How it was tested

<!--
The tests you extended and ran, and what you drove by hand: the setup form,
a render, tests/host_e2e.sh, or a real host. A role or task that has only been
read is untested.
-->

## Checklist

- [ ] `tools/py -m unittest discover -s tests` passes, and I extended the test for the flow I changed.
- [ ] Changed the host, the image or `agents-sync`, and ran `tests/host_e2e.sh`.
- [ ] Changed Terraform, and ran `terraform validate` for every deployment mode.
- [ ] Added a Hermes config key, and checked it against the docs and the pinned image's source.
- [ ] Roles, tasks and `soul/` stay generic: no company, product, person or chat id.
- [ ] No secret, real chat id or internal hostname anywhere in the change.
- [ ] Raised the version with a new `CHANGELOG.md` entry. Merging this publishes it.
- [ ] Every security scan passes, and no finding was silenced instead of fixed.
- [ ] Added a step that uses an action, and pinned it by commit SHA with the version in a trailing comment.
