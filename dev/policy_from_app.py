"""Turn the resident app's src/lib/policy.ts into utility_billing/resident_policy.py (same text on the server's /resident-privacy)."""
import os
import re
import sys

src = open(sys.argv[1], encoding="utf-8").read()
updated = re.search(r"POLICY_UPDATED = '([^']+)'", src).group(1)


def sections(block):
	out = []
	for m in re.finditer(r"title: '([^']*)',\s*body: \[(.*?)\],\s*\}", block, re.S):
		out.append((m.group(1), re.findall(r"'([^']*)'", m.group(2))))
	return out


en = sections(src.split("const EN")[1].split("const UR")[0])
ur = sections(src.split("const UR")[1].split("export function")[0])
assert len(en) == len(ur) == 8, (len(en), len(ur))

lines = ['# Copyright (c) 2026, SoftVerx. All rights reserved. See license.txt.',
         '"""The resident app\'s privacy policy (APP-19, M5), served at /resident-privacy. The same text as the app\'s src/lib/policy.ts:',
         'a change there is made here too (made from it by a script, v1.8.0)."""', '',
         f'UPDATED = "{updated}"', '']
for name, secs in (("EN", en), ("UR", ur)):
	lines.append(f"{name} = [")
	for title, body in secs:
		lines.append(f"\t({title!r}, [")
		for b in body:
			lines.append(f"\t\t{b!r},")
		lines.append("\t]),")
	lines.append("]")
	lines.append("")
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(lines))
print("sections", len(en), len(ur), "updated", updated)
