---
name: scripting
description: Use for standalone browser scripts and no-agent cron.
author: tim-toothed
---
# Browser scripts

Run with Hermes Python in the target Hermes home. Open one context per process before importing Harness helpers.

```python
import sys
from hermes_constants import get_hermes_home
sys.path.insert(0, str(get_hermes_home() / 'plugins'))
from browsered.scheduled import harness

with harness() as b:
    b.goto_url('https://example.com/')
    b.wait_for_element('h1')
    print(b.js('document.querySelector("h1").innerText'))
```

For a named profile use `harness(profile_id=...)` after selection per `browsered:operations`. Verify the active account before accessing private data. Check writes in history after an uncertain result, including cleanup errors.

Test once and compare stdout with the page. Save scheduled scripts under `$HERMES_HOME/scripts/`, set `script` to the relative filename and `no_agent=true`. Print only the report.
