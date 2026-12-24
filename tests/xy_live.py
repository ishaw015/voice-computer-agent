"""Run one real command with the test-only guarded confirmation.
USES ONE GEMINI REQUEST PER RUN. Open tests/noname_target.py first, then from the project folder:
    .venv\\Scripts\\python tests\\xy_live.py sequential|pipeline "click the green circle" """
import sys

import xy_guard  # also puts the project folder on the import path

xy_guard.install()
mod, text = sys.argv[1], sys.argv[2]
args = ["--text", text, "--delay", "1", "--tag", "noname-test-2"]
if mod == "pipeline":
    from agent.pipeline import main
    args.append("--no-fast-path")
else:
    from agent.sequential import main
main(args)
