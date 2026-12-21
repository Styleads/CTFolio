Preview local tool inventory and record verified environment information.

Run `ctf-agent setup --json` for a preview. Explain the environment, tool availability, and optional package actions. Save the inventory with `ctf-agent setup --apply --json` only if the user asks to save it. For a package transaction, show the exact proposed command first and let the user authorize and run the selected transaction from their terminal. Forward no credentials.
