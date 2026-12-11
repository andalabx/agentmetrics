# Keep the test suite from writing the real first-run key file in the home directory.

import os

os.environ.setdefault("AGENTMETRICS_KEY_FILE", "")
# A developer's .env.local may select development; the suite must see the production defaults.
os.environ["ENVIRONMENT"] = "production"

# The suite must never download prices. Set before any test module reads the app settings.
os.environ.setdefault("AGENTMETRICS_PRICE_SOURCE", "off")
