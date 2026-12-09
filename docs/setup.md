# Setup

Use this protocol to configure Gongyu on the owner's machine. Obtain approval for the installation scope and local bindings. Keep local model names, permissions, and evidence on that machine.

## 1. Inspect the host

Run `gongyu doctor --json`. Read `selection`, `issues`, and `summary.state`. Default discovery checks PATH. Use `--probe-versions` only when you need version evidence. On a converged host with no requested changes, report the primary launch command and stop.

## 2. Confirm the scope

- For `fresh` or `needs-onboarding`, verify the available harnesses and models. Ask the owner which harnesses to configure and which model row to assign as Primary Tech Lead.
- Choose `herdr` for worker dispatch inside Herdr GUI. Both `hc` and `herdr-app` must be available for dispatch. Choose `none` for role files only.
- For `needs-apply`, inspect the pending actions. Review upstream differences before authorizing `--update-core`.
- For `needs-attention`, inspect the reported path or missing CLI. Resolve ownership conflicts with the owner before applying changes.

Use an explicit `--harnesses` list to provision roles before installing those harnesses. Strict verification requires every selected harness on PATH. With `--runtime herdr`, both `apply` and `doctor` require `hc` and `herdr-app` on PATH, including when you use existing manuals.

## 3. Apply and complete the bindings

Run `gongyu apply --dry-run` with the approved scope. For example:

```sh
gongyu apply --dry-run --harnesses claude,codex --runtime herdr
gongyu apply --harnesses claude,codex --runtime herdr
```

Require exit code `0` from the preview before running the matching `gongyu apply` command. Supply custom harness homes on both commands. The saved scope contains harness names, runtime, and manual policy.

Read `gongyu show roles/local-tech-lead.md.template`. Create `~/.agents/local/tech-lead.md` if missing. Edit an existing file in place. Preserve earned sample counts, excluded rows, and the owner's delegation limits. Remove unused rows and replace every starter placeholder. Local command examples may use arguments such as `hc read <t>`. In `## Active Matrix`, declare one Primary Tech Lead and one matching `assigned` row. Use concrete models and efforts. Specify the effort when needed to distinguish two rows of the same model. Start new rows at `n = 0`.

Run `gongyu apply` again with any custom homes. Read back the generated role and verify the owner-approved bindings. The second apply uses the saved scope.

## 4. Verify convergence

Run `gongyu doctor --strict` with the same home overrides. Require exit code `0` and state `converged`. When `selection.runtime` is `herdr`, give the owner the primary launch command with its verified model and effort. Follow the [usage guide](usage.md) inside Herdr GUI to launch the lead and run the 2-step smoke test. For `none`, report role-file convergence. Check [effective permissions](permissions-and-safety.md) before launching a session.

## Remove an installation

Run `gongyu uninstall --dry-run` with the installation's home options. Review the paths marked `remove` or `skip` and resolve any reported conflicts. Run `gongyu uninstall` with the same options. Check the exit code and inspect the removal plan again. A clean second preview reports zero planned removals. The owner keeps `~/.agents/local/` for future installations.
