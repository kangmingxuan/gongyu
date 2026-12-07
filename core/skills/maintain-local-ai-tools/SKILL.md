---
name: maintain-local-ai-tools
description: "Inventory, update, and verify installed AI assistant CLIs, AI editor extensions, and their companion services. Use for local AI tool maintenance or checking whether an AI tool update took effect. Excludes desktop-app maintenance, model downloads, project dependencies, shared development-baseline changes, and new tool installation."
---

# Maintain Local AI Tools

## Set the Scope

- Use the current execution host unless the user names another machine.
  Record the host and OS. Do not expand a local task to other devices.
  For a requested remote host, use its established access method and verify
  its identity before inspection or changes. Preserve the requested access scope.
- For an audit or version check, keep operations read-only. For an update
  request, complete the updates already authorized by the user. Do not ask
  again for the same scope. Skill invocation alone does not authorize updates.
- Limit a named-tool request to that tool and its required components.
  For an all-tools request, include installed AI assistant CLIs, AI editor
  extensions, and services installed specifically to support those tools.
  Do not install missing products or unrelated updates.
- Treat desktop apps, standalone MCP servers, plugin or skill catalogs,
  model runtimes or weights, and general language servers as separate tasks.
  Do not include them implicitly. For an explicit request, use their relevant
  maintenance workflow separately. If no such workflow exists, report the item
  as out of scope instead of changing it. An updated CLI does not update its
  desktop app.

## Establish Installation Ownership

- Resolve tools in a login shell. Inspect `mise current`, `mise which <tool>`,
  and the applicable mise configuration before diagnosing a missing or wrong
  runtime. Distinguish mise-managed, project-local, and agent-bundled runtimes.
  Do not update project-local dependencies or agent-bundled runtimes separately.
  Let the parent product's supported updater manage its bundled components.
- Identify each product from its resolved executable, version output, and
  installation metadata. A matching command name alone is insufficient.
  Check alternate executable paths when resolution suggests duplicate installs.
- Use the relevant installed-package listing, editor extension inventory, or
  service registration to establish ownership. Record the installation method,
  current version, and selected release channel when available.
- For editor extensions, record the editor, profile, and local or remote
  extension host. Update only the identified scope. If several installations
  are equally plausible, resolve the target before changing any of them.
- When oh-my-devenv manages the machine, locate its source with
  `chezmoi source-path`. Read the relevant manifests, mise configuration, and
  local-overlay contract. Keep those files authoritative. Do not create a
  second persistent tool or version inventory in this skill.
- Preserve managed shell files, baseline pins, and machine-specific overlays.
  Do not use an update mode that rewrites those files. If an update requires a
  shared baseline change, stop that tool and report the dependency. Locate
  `.agents/skills/refresh-devenv-baseline/SKILL.md` in the chezmoi source for the
  separate repository task. If absent, report the missing workflow. Continue
  independent tools.
- A permission error or a non-login shell lookup failure does not prove that
  a tool is absent. Record inaccessible surfaces as unknown.

## Select and Run Updates

- Confirm the supported update method from the installed tool's help or
  current official documentation. Installation ownership takes precedence over
  a generic self-update recommendation. Use the owning package manager when a
  tool's updater would migrate its installation. If no supported method retains
  ownership, stop that tool and report the conflict. Do not switch channels to
  obtain a newer version. Preserve an explicitly requested version or channel.
- Check relevant release notes for migration requirements and OS or runtime
  constraints. Before mutation, compare the planned package changes, privilege
  scope, migrations, and service interruptions with the user's authorization.
  Unless the user states otherwise, a general update request covers the owner's
  supported in-channel update, its required dependencies, and the tool's own
  configuration migration. It also covers privileges required for that
  existing installation and a brief stop of the selected companion service
  when the supported updater requires it. Follow platform approval prompts.
  It does not cover broader privileged changes, interruption of unrelated
  services or active coding sessions, or an irreversible data migration.
  A major version does not by itself require renewed approval. Stop the
  affected item if its concrete effects exceed that authorization. Explain
  those effects and obtain the missing authorization. An incompatible baseline
  remains a separate repository task.
- Record the affected configuration state and the owning manager's relevant
  installed-package versions before updating. Use existing status, diff, and
  package-list commands. When oh-my-devenv manages the machine, include
  `chezmoi status` and the mise configuration state. Preserve pre-existing
  changes. Keep raw configuration values out of reports. Use the installer's
  plan or dry run when available to identify dependency changes without
  upgrading unrelated packages.
- Identify the supported recovery method and whether the previous version is
  obtainable. Back up only the configuration files that an authorized
  migration can change. Exclude credential stores, authentication files, and
  configuration files whose documented format permits inline credentials or
  authorization headers. Do not read their contents or resolve secret
  references to decide whether a copy is safe. If an excluded file needs
  migration recovery, report the missing backup and apply the
  recovery-limitation rule below. Store permitted backups in a directory
  accessible only to the user, outside any repository or shared temporary
  directory. Report its path and leave its
  removal to the user. Do not promise rollback if old binaries are unavailable
  or data changes are irreversible. If a recovery limitation adds a material
  risk outside the authorized scope, stop that tool, report the limitation,
  and obtain authorization for the added risk.
- Prefer the installer's documented option to preserve PATH and shell files.
  Preserve its signature or checksum verification. Do not disable verification
  to complete a download or installation.
- Update one tool at a time. Retain the pre-update version, the command result,
  and a concise error when present. Reuse installed CLI and package-manager
  interfaces instead of recreating package parsing or update logic in prose.
- After a failed or interrupted update, inspect the installed state before
  retrying. Retry once only when the failure is transient and the operation is
  safely repeatable. If recovery is needed, the update authorization covers a
  rollback to the recorded pre-update version through the same owner, when it
  preserves current data. For any other rollback, stop that tool, report the
  recovery requirement, and obtain authorization before acting. Verify any
  rollback with the same installation and functional checks. Continue independent work.
- Do not expand recovery into deleting lock files or shared package trees,
  broad permission changes, or package cleanup without authorization for those
  effects. Evaluate force options by their documented behavior, not their name.
  If an installer waits for input or stalls, inspect its prompt and progress.
  Do not auto-accept new terms or scope changes, start a competing installer,
  or kill the owning package manager to force completion. Report an unresolved wait.
- Do not restart active coding sessions or dependent services solely to make
  the result appear complete. Use an already-authorized restart when needed;
  otherwise report the activation step that remains.
- Keep credentials, authentication stores, account settings, and unrelated
  package cleanup outside this workflow. Report a login requirement without
  printing tokens or replacing the user's authentication state.

## Verify Each Result

- Resolve the executable again in a fresh login shell. Check its path and
  version. If a different installation still takes precedence, report that
  conflict instead of claiming that the active tool was updated.
- Compare affected configuration and package state with the pre-update record.
  Distinguish expected dependencies from unrelated changes. Do not attribute
  pre-existing or concurrent changes to the updater without evidence. Report
  unexpected changes and stop further dependent updates. Do not overwrite
  user changes in an attempt to restore the earlier snapshot.
- Run the smallest relevant read-only health check or harmless functional
  probe. Inspect a diagnostic command's behavior before using it; do not use
  an automatic repair mode as a health check. Avoid paid model requests unless
  the user includes them in the verification scope.
- For an extension, read back its version in the same profile and extension
  host. Distinguish installation from activation after an editor reload.
- For a companion service, verify registration and a supported health signal.
  Prefer the running service's version response to establish activation.
  Process paths and start times can support that evidence, but do not prove
  the loaded version by themselves. A replaced binary is not activation proof.
- Separate the installed version, fresh-process verification, and active-instance
  state. This includes the agent running the maintenance, IDE terminals, and
  GUI-launched processes. If their version cannot be observed, mark activation
  unverified or awaiting restart. Do not terminate the current session to verify it.
- Reconcile updater errors with the final observed state. A successful version
  readback can establish installation, but it cannot establish service health
  or complete recovery from an error by itself.
- Mark update currency as unverified when the update source is inaccessible
  or no reliable update check exists. Keep any verified local version result.
  An official release comparison must match the installation's channel and platform.

## Report

State the machine, scope, and outcome. Use a concise table:

| Tool / component | Installation owner / scope | Before | Installed after | Activation / verification / next action |
| --- | --- | --- | --- | --- |

Distinguish updated and verified, already current, installed but awaiting
activation, restored after failure, failed, and unverified results. Claim already
current only when a supported update check or matching official release evidence
establishes it. Report side effects, backup paths, recovery results, and the
decisive error for incomplete items. State when live functional verification
was skipped and why. Do not equate a newer version with a working tool.
