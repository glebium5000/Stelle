# Licence exceptions

The licence check (`scripts/check_licences.py`) fails on any dependency whose licence is GPL, AGPL, LGPL, SSPL, BSL, Commons Clause or unknown. A package listed here passes anyway.

Add a row only with a reason. Copy the licence exactly as the check prints it. If the package changes its licence, the row stops matching and the check fails again.

Ecosystem is `python` or `npm`.

| Ecosystem | Package | Licence | Reason |
| --- | --- | --- | --- |
