# Rust workflow maintenance

New sessions on either subtitle channel use the exact [stable Rust lock](so-package-lock.json). Loom 0.5.28 reads both `new_cli_and_mcp` and `beta_new_cli_and_mcp` and locates the template through `new_beta_so_workflow`. These are schema keys. The lock’s `channel` and exact numeric version select the stable host. Resume each older instance on its own file, version, binding and executable.

Read the [skill](../../SKILL.md) and [node map](node-to-file-map.md) first. Run the verified host’s `--no-compat-hint --guide`, `--version` and `--capabilities`. Use the returned English guide and Lua 5.4 builder. Author revisions with `Edit(workflow, input)` on a fresh external base. An older unstarted version may require exporting and rebuilding the unchanged graph on the target host before applying Edit. Never upgrade a live instance.

Keep draft, script, result files and compile audit outside the installed skill. Compile against the absolute owning skill root, check dataflow and all exit paths, and verify the generated portable copy preserves the same nodes and gates. Deploy only the generated portable template. Run both a successful and a rejected-then-corrected handoff. Require a readable SRT validation record on both translated and downloaded delivery routes. See [handoffs](../../references/rust-stable.md#evidence-required-before-delivery).
