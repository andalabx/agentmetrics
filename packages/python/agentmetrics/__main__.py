# `python -m agentmetrics <command>` runs the same program as the `agentmetrics` command.
# The npx launcher uses it when the command itself is not on the PATH.

from agentmetrics.cli import main

if __name__ == "__main__":
    main()
