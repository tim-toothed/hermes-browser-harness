import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # browsered.run supplies traced helpers at execution time.
    from browsered.helpers import cdp, current_tab, js, switch_tab

x = current_tab()["targetId"]
y = cdp("Target.createTarget", url="about:blank")["targetId"]
a = time.perf_counter()
for i in range(12):
    switch_tab(y)
    switch_tab(x)
    assert js("1", target_id=y) == 1
print(
    round((time.perf_counter() - a) * 1000),
    cdp("Target.getTargetInfo", targetId=y)["targetInfo"]["attached"],
)
assert switch_tab(x) == switch_tab(x)
try:
    js("throw Error(123)", target_id=y)
except RuntimeError:
    pass
else:
    raise AssertionError()
assert not cdp("Target.getTargetInfo", targetId=y)["targetInfo"]["attached"]
print("exception detach OK")
cdp("Target.closeTarget", targetId=y)
