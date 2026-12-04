"""The release shown to users: v<major>.<minor> (user, 2026-12-04: "version nos should also be mentioned at some suitable place on the
UMS ... we may display app name with as v1.1, v1.2, v1.3"). Each release to a server raises it and is tagged in Git (notes/releases.md)."""

import utility_billing


def label() -> str:
	major, minor = (utility_billing.__version__.split(".") + ["0"])[:2]
	return f"v{major}.{minor}"
