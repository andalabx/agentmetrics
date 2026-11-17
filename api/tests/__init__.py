"""Keep the test suite from writing the real first-run key file in the home directory."""
import os

os.environ.setdefault("AGENTMETRICS_KEY_FILE", "")
