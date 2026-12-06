# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.
"""/portal: the residents' web portal (v1.6, WEB-01 to 06). The page is a shell; everything it shows comes from the resident API
(utility_billing.api.resident_v1) under the resident's own sign-in, so the page itself reads nothing and needs no desk session."""

from utility_billing import version
from utility_billing.hooks import _V

no_cache = 1
sitemap = 0


def get_context(context):
	context.version = version.label()
	context.product = "Smart UMS"
	context.asset_version = _V
	return context
